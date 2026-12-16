// Run against an isolated copy of a trusted delivery. No browser or server.
import assert from 'node:assert/strict'
import {pathToFileURL} from 'node:url'

const L = process.argv[2]
assert.ok(L, 'node evals/factory_endurance.mjs <copy> [--baseline]')
const baseline = process.argv.includes('--baseline')
// Same two layouts as docs/reports/20261216-factory-comparison/endurance.mjs.
const {createEmptyState,placeEntity}=await import(pathToFileURL(L+'/src/world.js'))
const {T_IRON,T_COPPER,T_COAL}=await import(pathToFileURL(L+'/src/data.js'))
const {update,setResearch,researchRemaining}=await import(pathToFileURL(L+'/src/sim.js'))
const {serialize,deserialize}=await import(pathToFileURL(L+'/src/save.js'))
function buildLi(balanced){
 let w=createEmptyState(60,44,55)
 function put(t,x,y,d=0){let a=placeEntity(w,t,x,y,d);assert.ok(a,t+x+','+y);return a}
 function mine(t,x,y,d){w.terrain[y*60+x]=t;w.ore[y*60+x]=9000;put('miner',x,y,d)}
 for(let [y,t] of [[6,T_IRON],[12,T_COPPER]]){
  mine(t,2,y,0);put('belt',3,y);put('furnace',4,y);mine(T_COAL,4,y-2,1);put('belt',4,y-1,1);put('belt',5,y)
 }
 if(balanced){
  mine(T_IRON,6,1,1);put('belt',6,2,1);put('furnace',6,3,1)
  mine(T_COAL,8,3,2);put('belt',7,3,2);put('belt',6,4,1);put('belt',6,5,1)
 }
 put('assembler',6,6).recipe='gear';put('belt',8,6);put('assembler',9,6).recipe='science-red'
 for(let x=6;x<9;x++)put('belt',x,12)
 for(let y=12;y>=8;y--)put('belt',9,y,3)
 put('belt',11,6);put('lab',12,6)
 setResearch(w,'mining-1');return w
}

function inspect(w) {
  const machines = [...w.entities.values()].filter(e => e.type === 'assembler')
  const red = machines.find(e => e.recipe === 'science-red')
  const gear = machines.find(e => e.recipe === 'gear')
  return {
    points: w.research.total, techs: w.research.completed.length,
    copper: red.input['copper-plate'] || 0, gears: red.input.gear || 0,
    queued: gear.output.gear || 0, red: red.output['science-red'] || 0,
    needRed: researchRemaining(w, 'science-red'),
    needGreen: researchRemaining(w, 'science-green'),
    greenLine: machines.some(e => e.recipe === 'science-green')
  }
}

function classify(samples) {
  const end = samples.at(-1)
  if (samples.slice(-3).some(s => s.points !== end.points)) return 'progress'
  if (end.needGreen > 0 && !end.needRed && !end.greenLine && end.red > 0) return 'recipe-gate'
  if (end.needRed && samples.slice(-3).every(s =>
    s.copper >= 24 && !s.gears && s.queued && !s.red)) return 'input-deadlock'
  return 'unknown-stall'
}

const failures = []
for (const balanced of [false, true]) {
  for (const hz of [30, 60]) {
    let uninterrupted
    for (const reload of [false, true]) {
      let w = buildLi(balanced)
      const samples = []
      for (let frame = 1; frame <= hz * 600; frame++) {
        update(w, 1 / hz)
        if (reload && frame === hz * 300) {
          const before = inspect(w)
          w = deserialize(JSON.parse(JSON.stringify(serialize(w))))
          assert.deepEqual(inspect(w), before)
        }
        if (frame % (hz * 60) === 0) samples.push(inspect(w))
      }
      if (reload) assert.deepEqual(samples, uninterrupted)
      else uninterrupted = samples
      const result = classify(samples)
      const last = samples.at(-1)
      const pass = baseline
        ? (balanced ? result === 'recipe-gate' && last.points === 96 && last.techs === 5
                    : result === 'input-deadlock' && last.points === 24 && last.techs === 2)
        : (result === 'recipe-gate' && last.points === 96 && last.techs === 5)
      console.log(JSON.stringify({balanced, hz, reload, result, pass, points: samples.map(s => s.points), last}))
      if (!pass) failures.push({balanced, hz, reload, result})
    }
  }
}
assert.deepEqual(failures, [], 'Unexpected stall or missing recipe gate')
