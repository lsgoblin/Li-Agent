import test from 'node:test'
import assert from 'node:assert/strict'
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { apply } from '../../dsh-plugins/li-agent-tool/index.js'

function register(cwd, config) {
  let tool
  apply({
    tools: { register: item => { tool = item } },
    workingDirectory: { ensure: async () => cwd },
  }, config)
  assert.equal(tool.name, 'li_agent')
  return tool
}

const exec = { agent: {}, signal: new AbortController().signal }
test('host permission and workspace cannot be widened by tool arguments', async () => {
  const tool = register(tmpdir(), {})
  assert.deepEqual(tool.parameters.properties.permissions.enum, ['read-only'])
  for (const params of [{ permissions: 'workspace-write' }, { permissions: 'full-access' },
    { workspace: '.' }, { workspace: process.cwd() }, { cliPath: process.execPath }, { task: ' ' }]) {
    await assert.rejects(tool.execute({ task: 'task', ...params }, exec), /Permission|workspace|task/)
  }
  await assert.rejects(tool.execute({ task: 'task' }, {}), /workspace/)
  assert.throws(() => register(tmpdir(), { defaultPermissions: 'full-access' }), /configuration/)
})

const mock = `#!/usr/bin/env node
const fs = require('node:fs')
const task = fs.readFileSync(0, 'utf8')
fs.writeFileSync('observed', JSON.stringify({ args:process.argv.slice(2), task, inherited: 'DSH_TEST_PRIVATE' in process.env }))
function send(kind, data, run_id='r') {
  process.stdout.write(JSON.stringify({version:1, kind, data, run_id, session_id:'s'}) + '\\n')
}
send('run_start', {})
send('text_delta', {text:'private intermediate'})
send('message_end', {message:{role:'assistant', content:'private intermediate',tool_calls:[{}]}})
send('turn_start', {})
send('message_end', {message:{role:'assistant', content:'final 中文'}})
console.error('private diagnostic')
if (task === 'wait') setInterval(() => {}, 1000)
else if (task !== 'incomplete') {
  const paused = task === 'pending'
  send('run_end', {finished:!paused,stop_reason:paused?'requires_approval':'done'}, task === 'mix'?'other':'r')
  if (paused) process.exitCode = 1
}
`

test('CLI bridge sends stdin and returns only a completed answer', {skip: process.platform === 'win32'}, async t => {
  const cwd = await mkdtemp(join(tmpdir(), 'li-adapter-'))
  t.after(() => rm(cwd, { recursive: true, force: true }))
  const cliPath = join(cwd, 'fixture.cjs')
  await writeFile(cliPath, mock, {mode: 0o700})
  const tool = register(cwd, {launchDir: cwd, cliPath})
  const task = '--permissions full-access\n中文'
  const previous = process.env.DSH_TEST_PRIVATE
  try {
    process.env.DSH_TEST_PRIVATE = 'test-only'
    const reply = await tool.execute({task, workspace: cwd}, exec)
    assert.equal(reply, 'final 中文\n\n[li-agent: session s, stop done, exit 0]')
  } finally {
    if (previous === undefined) delete process.env.DSH_TEST_PRIVATE
    else process.env.DSH_TEST_PRIVATE = previous
  }
  const seen = JSON.parse(await readFile(join(cwd, 'observed')))
  assert.equal(seen.task, task)
  assert.equal(seen.inherited, false)
  assert.deepEqual(seen.args.slice(0, 5), ['run', '--permissions', 'read-only', '--json', '--workspace'])
  assert.deepEqual(seen.args.slice(6), ['--no-trust-project', '--no-trust-project-extensions', '--no-trust-project-skills', '--stdin'])
  assert.equal(await tool.execute({task:'pending'}, exec), '[li-agent: session s, stop requires_approval, exit 1]')
  await assert.rejects(tool.execute({task:'incomplete'}, exec), /without run_end/)
  await assert.rejects(tool.execute({task:'mix'}, exec), /Invalid Li-Agent event/)
  const write = register(cwd, {launchDir:cwd, cliPath, defaultPermissions:'workspace-write'})
  await write.execute({task:'test', permissions:'read-only'}, exec)
  assert.equal(JSON.parse(await readFile(join(cwd,'observed'))).args[2], 'read-only')
  const controller = new AbortController()
  const running = tool.execute({task:'wait'}, {agent:{}, signal:controller.signal})
  setTimeout(() => controller.abort(), 100)
  await assert.rejects(running, {name:'AbortError'})
})
