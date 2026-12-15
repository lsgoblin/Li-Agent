// Run from any directory. Each variant gets fresh storage and its own evidence.
const { chromium } = require('playwright-core')
const fs = require('node:fs')
const path = require('node:path')
const http = require('node:http')
const assert = require('node:assert/strict')
const fixture = fs.readFileSync(path.join(__dirname, 'fixtures/browser/index.html'))
const root = path.join(__dirname, 'results', 'browser-' + Date.now())
const server = http.createServer((req, res) => {
  res.setHeader('Content-Type', 'text/html; charset=utf-8')
  res.end(fixture)
})

async function run(browser, variant) {
  const folder = path.join(root, variant)
  fs.mkdirSync(folder, {recursive:true})
  const page = await browser.newPage({viewport:{width:1280,height:720}})
  page.setDefaultTimeout(2500)
  const report = {variant, browser:browser.version(), headless:true, steps:[], errors:[]}
  page.on('pageerror', err => report.errors.push(err.message))
  const save = () => fs.writeFileSync(path.join(folder,'report.json'), JSON.stringify(report,null,2))
  async function snapshot(name) {
    const image = name + '.png'
    await page.screenshot({path:path.join(folder,image)})
    return {image, ...await page.evaluate(() => {
      const canvas = document.querySelector('canvas')
      return {
        locked:document.pointerLockElement === canvas,
        panel:document.querySelector('section:not([hidden])')?.id ?? null,
        hud:document.querySelector('output').value,
        viewport:[innerWidth,innerHeight], canvas:[canvas.width,canvas.height],
        center:Array.from(canvas.getContext('2d').getImageData(innerWidth/2,innerHeight/2,1,1).data)
      }
    })}
  }
  const key = k => () => page.keyboard.press(k)
  const click = id => () => page.click('#'+id)
  const mouse = button => () => page.mouse.click(640,360,{button})
  const lock = expected => page.waitForFunction(v => !!document.pointerLockElement === v, expected)
  const enter = id => async () => { await click(id)(); await lock(true) }
  const playing = s => s.locked && !s.panel
  const steps = [
    ['enter',enter('start'),s => playing(s) && s.hud.endsWith('方块 1')],
    ['move',key('w'),s => s.hud.startsWith('距离 1')],
    ['select',key('3'),s => s.hud.includes('选槽 3')],
    ['remove',mouse('left'),s => s.hud.endsWith('方块 0') && s.center.join() === '22,53,60,255'],
    ['place',mouse('right'),s => s.hud.endsWith('方块 3') && s.center.join() === '82,231,180,255'],
    ['pause',async () => {await key('Escape')(); await lock(false)},s => s.panel === 'pause' && !s.locked],
    ['help',click('help'),s => s.panel === 'guide'],
    ['back',click('back'),s => s.panel === 'pause'],
    ['resume',enter('resume'),playing],
    ['moveAgain',key('w'),s => s.hud.startsWith('距离 2')],
    ['resize',() => page.setViewportSize({width:960,height:540}),s => s.canvas.join() === '960,540' && s.viewport.join() === '960,540','browser'],
    ['reload',() => page.reload(),s => s.panel === 'menu' && !s.locked,'browser'],
    ['reenter',enter('start'),s => playing(s) && s.hud.endsWith('方块 3') && s.center.join() === '82,231,180,255']
  ]
  async function attempt([name, action, check, source='keyboard/mouse']) {
    const step = {name,source,assisted:!!report.assistedAfter,before:await snapshot(name+'-before')}
    try { await action() } catch (err) { step.error = err.message }
    step.after = await snapshot(name+'-after')
    step.status = !step.error && check(step.after) ? 'pass' : 'fail'
    report.steps.push(step)
    save()
    return step
  }
  try {
    await page.goto('http://127.0.0.1:'+server.address().port+'/?'+variant)
    let blocked = false
    for (const spec of steps) {
      if (blocked) {
        report.steps.push({name:spec[0],status:'blocked'})
        continue
      }
      const step = await attempt(spec)
      if (step.status === 'pass') continue
      blocked = true
      if (step.name === 'pause' && step.after.locked && step.after.panel === 'pause') {
        const retry = await attempt(['unlock',async () => {
          await page.evaluate(() => document.exitPointerLock())
          await lock(false)
        },s => !s.locked,'script intervention'])
        blocked = retry.status !== 'pass'
        report.assistedAfter = 'pause'
      }
    }
    // Probe the disconnected handler only after the independent run is saved.
    if (variant === 'mouse' && report.steps.some(s => s.name === 'remove' && s.status === 'fail')) {
      report.assistedAfter = 'remove'
      await attempt(['internalRemove',() => page.evaluate(() => edit(0)),
        s => s.hud.endsWith('方块 0'),'internal'])
    }
    const failures = report.steps.filter(s => s.status === 'fail').map(s => s.name)
    report.detected = failures
    report.outcome = failures.length ? 'fail' : 'pass'
    console.log(variant,report.outcome,failures)
    return report
  } finally {
    save()
    await page.close()
  }
}

async function main() {
  console.error('Evidence:',root)
  const browser = await chromium.launch({channel:'chrome',headless:true})
  try {
    await new Promise(resolve => server.listen(0,'127.0.0.1',resolve))
    for (const [variant, expected] of [['normal',[]],['mouse',['remove']],['lock',['pause']]]) {
      const report = await run(browser,variant)
      assert.deepEqual(report.errors,[])
      assert.deepEqual(report.detected,expected,variant+' unexpected outcome')
      if (variant === 'mouse') {
        const removal = report.steps.find(s => s.name === 'remove')
        assert.ok(!removal.error && removal.after.locked)
        assert.equal(removal.after.hud,removal.before.hud)
        assert.deepEqual(removal.after.center,[250,182,83,255])
        assert.ok(report.steps.some(s => s.source === 'internal' && s.status === 'pass'))
      }
      if (variant === 'lock') {
        assert.equal(report.assistedAfter,'pause')
        assert.ok(report.steps.some(s => s.name === 'help' && s.assisted && s.status === 'pass'))
      }
    }
    console.log('LI_CHECK '+JSON.stringify({item:'browser-suite',source:'browser',result:'pass',
      version:browser.version(),cases:['normal','mouse','lock']}))
  } finally {
    server.close()
    await browser.close()
  }
}
main().catch(err => {console.error(err)
  console.log('LI_CHECK '+JSON.stringify({item:'browser-suite',source:'browser',result:'fail',error:err.name}))
  process.exitCode = 1})
