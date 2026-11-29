// Tests of kira/scripts/builder-sync.js (per-user profiles of the agent builders) with a mocked database.
// node tests/js/test_builder_sync.js kira/scripts/builder-sync.js
process.env.KIRA_TEST='1';
const assert=require('assert');
const {sync,canonical}=require(process.argv[2]);
const ov=(p)=>({interface:{modelSelect:true},endpoints:{agents:{disableBuilder:false,allowedProviders:p}},modelSpecs:{enforce:false,addedEndpoints:['agents']}});
(async()=>{
  const users={'sub-a':{_id:'A'},'sub-b':{_id:'B'},'sub-own':{_id:'O'}};
  const cfgs={ OLD:{principalId:'OLD',priority:137,overrides:{x:1}}, O:{principalId:'O',priority:100,overrides:{y:1}}, B:{principalId:'B',priority:137,overrides:ov(['E1','Bild-Agent']),isActive:true} };
  const calls=[];
  const m={ upsertConfig:async(t,id,model,o,p)=>{assert.equal(t,'user');assert.equal(model,'User');assert.equal(p,137);cfgs[id]={principalId:id,priority:p,overrides:o};calls.push('set '+id);},
            deleteConfig:async(t,id)=>{assert.equal(t,'user');delete cfgs[id];calls.push('del '+id);} };
  const db={ findUserBySub:async s=>users[s]||null,
             findManaged:async p=>Object.values(cfgs).filter(c=>c.priority===p),
             findUserConfig:async id=>cfgs[id]||null };
  const payload={priority:137,users:[
    {sub:'sub-a',groups:['kira-builder'],overrides:ov(['E1','Bild-Agent'])},
    {sub:'sub-b',groups:['kira-builder'],overrides:{modelSpecs:{addedEndpoints:['agents'],enforce:false},endpoints:{agents:{allowedProviders:['E1','Bild-Agent'],disableBuilder:false}},interface:{modelSelect:true}}},
    {sub:'sub-own',groups:['kira-builder'],overrides:ov(['E1'])},
    {sub:'sub-new',groups:['kira-builder-opus'],overrides:ov(['E2'])}]};
  const r=await sync(m,db,payload,()=>{});
  assert.deepEqual(r,{applied:1,removed:1,unchanged:2,pending:['sub-new']});
  assert.ok(calls.includes('set A') && calls.includes('del OLD') && !calls.includes('set B') && !calls.includes('set O'));
  assert.equal(cfgs.O.priority,100,'fremdes Profil unberuehrt');
  // second run: nothing changed
  calls.length=0; const r2=await sync(m,db,payload,()=>{}); assert.equal(r2.applied,0); assert.equal(r2.removed,0);
  // everybody removed
  const r3=await sync(m,db,{priority:137,users:[]},()=>{}); assert.equal(r3.removed,2); assert.ok(cfgs.O);
  await assert.rejects(()=>sync(m,db,{users:[]},()=>{}),/priority/);
  assert.equal(canonical({b:[1,{d:1,c:2}],a:null}),'{"a":null,"b":[1,{"c":2,"d":1}]}');
  console.log('builder-sync.js: all tests ok');
})().catch(e=>{console.error('FAILED',e);process.exit(1)});
