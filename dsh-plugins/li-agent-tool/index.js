import { spawn } from 'node:child_process'
import { realpath } from 'node:fs/promises'
import { homedir } from 'node:os'
import { isAbsolute, join, resolve } from 'node:path'

const MAX_RESULT = 30000
const MAX_LINE = 8 * 1024 * 1024
const KEYS = new Set(['task', 'permissions', 'workspace'])
const READ_ONLY = 'read-only'
const WRITE = 'workspace-write'

export const inject = ['tools', 'workingDirectory']

export function apply(ctx, config = {}) {
  const launchDir = config.launchDir ?? join(homedir(), 'Li-Agent')
  const bin = process.platform === 'win32' ? ['Scripts', 'li-agent.exe'] : ['bin', 'li-agent']
  const cliPath = config.cliPath ?? join(launchDir, '.venv', ...bin)
  const ceiling = config.defaultPermissions ?? READ_ONLY
  if (!isAbsolute(launchDir) || !isAbsolute(cliPath) || ![READ_ONLY, WRITE].includes(ceiling)) {
    throw new Error('Invalid Li-Agent host configuration')
  }
  const allowed = ceiling === WRITE ? [READ_ONLY, WRITE] : [READ_ONLY]
  ctx.tools.register({
    name: 'li_agent',
    description: 'Send a self-contained task in this workspace to a separate Li-Agent session. Uses its own model quota.',
    parameters: {
      type: 'object',
      properties: {
        task: { type: 'string', description: 'Task and constraints for Li-Agent.' },
        permissions: { type: 'string', enum: [...allowed] },
        workspace: { type: 'string', description: 'Optional absolute path matching the current workspace.' },
      },
      required: ['task'],
      additionalProperties: false,
    },
    output: {
      schema: { type: 'string' },
      render: (_args, value) => [{ type: 'text', text: value }],
    },
    async execute(args, exec) {
      if (!args || typeof args !== 'object' || Array.isArray(args)
          || Object.keys(args).some(key => !KEYS.has(key))
          || typeof args.task !== 'string' || !args.task.trim()) {
        throw new Error('Expected a non-empty Li-Agent task')
      }
      const { task, permissions = ceiling, workspace: requested } = args
      if (!allowed.includes(permissions)) throw new Error('Permission exceeds Li-Agent host policy')
      if (exec.agent == null) throw new Error('Li-Agent requires a session workspace')
      const cwd = await ctx.workingDirectory.ensure(exec.agent, exec.signal)
      if (!cwd || !isAbsolute(cwd)) throw new Error('Invalid session workspace')
      if (requested !== undefined && (typeof requested !== 'string' || !isAbsolute(requested)
          || resolve(requested) !== resolve(cwd))) {
        throw new Error('Li-Agent is limited to the current workspace')
      }
      const workspace = await realpath(cwd)
      exec.signal?.throwIfAborted()
      return runLiAgent({ cliPath, launchDir, task, permissions, workspace, signal: exec.signal })
    },
  })
}

function runLiAgent({ cliPath, launchDir, task, permissions, workspace, signal }) {
  // Let the CLI load its own connection. Do not forward DSH credentials or startup hooks.
  const env = {}
  for (const key of ['PATH', 'HOME', 'USERPROFILE', 'SYSTEMROOT', 'WINDIR', 'TMPDIR', 'TEMP', 'TMP', 'LANG']) {
    if (process.env[key] !== undefined) env[key] = process.env[key]
  }
  return new Promise((resolve, reject) => {
    const child = spawn(cliPath,
      ['run', '--permissions', permissions, '--json', '--workspace', workspace,
        '--no-trust-project', '--no-trust-project-extensions', '--no-trust-project-skills', '--stdin'],
      { cwd: launchDir, env, stdio: ['pipe', 'pipe', 'ignore'] })
    let pending = ''
    let session
    let run
    let answer = ''
    let end
    let failure
    let timer

    function stop(error) {
      if (failure) return
      failure = error
      child.kill('SIGINT')
      timer = setTimeout(() => child.kill('SIGKILL'), 5000)
      timer.unref()
    }
    const cancel = () => stop(signal.reason ?? new Error('Li-Agent cancelled'))
    signal?.addEventListener('abort', cancel, { once: true })

    function consume(line) {
      if (!line.trim()) return
      if (line.length > MAX_LINE || end) throw new Error()
      const event = JSON.parse(line)
      if (event.version !== 1 || !event.data) throw new Error()
      if (!run) {
        if (event.kind !== 'run_start' || !event.run_id || typeof event.session_id !== 'string') throw new Error()
        run = event.run_id
        session = event.session_id
      } else if (event.run_id !== run || event.session_id !== session || event.kind === 'run_start') {
        throw new Error()
      }
      if (event.kind === 'turn_start') answer = ''
      if (event.kind === 'message_end') {
        const message = event.data.message
        answer = message?.role === 'assistant' && !message.tool_calls?.length
          && typeof message.content === 'string' ? message.content.trim() : ''
      }
      if (event.kind === 'run_end') end = event.data
    }

    child.stdout.setEncoding('utf8')
    child.stdout.on('data', chunk => {
      if (failure) return
      try {
        const lines = (pending + chunk).split('\n')
        pending = lines.pop()
        if (pending.length > MAX_LINE) throw new Error()
        for (const line of lines) consume(line)
      } catch {
        stop(new Error('Invalid Li-Agent event stream'))
      }
    })
    child.on('error', () => { failure = new Error('Cannot start Li-Agent') })
    child.stdin.on('error', () => stop(new Error('Cannot submit Li-Agent task')))
    child.stdout.on('error', () => stop(new Error('Cannot read Li-Agent output')))
    child.on('close', code => {
      clearTimeout(timer)
      signal?.removeEventListener('abort', cancel)
      if (failure) return reject(failure)
      try {
        if (pending.trim()) consume(pending)
      } catch {
        return reject(new Error('Invalid Li-Agent event stream'))
      }
      if (!end) return reject(new Error('Li-Agent ended without run_end'))
      const reason = /^[a-z_]+$/.test(end.stop_reason) ? end.stop_reason : 'unknown'
      const id = /^[\w-]{1,128}$/.test(session) ? session : 'unavailable'
      const status = '[li-agent: session ' + id + ', stop ' + reason + ', exit ' + (code ?? -1) + ']'
      if (code !== 0 || end.finished !== true || reason !== 'done' || !answer) return resolve(status)
      const text = answer.length > MAX_RESULT ? answer.slice(0, MAX_RESULT) + '\n[truncated]' : answer
      resolve(text + '\n\n' + status)
    })
    child.stdin.end(task, 'utf8')
  })
}
