// Tests of kira/scripts/agent-groups.js (roles and agents per Keycloak group) with a mocked LibreChat database.
// node tests/js/test_agent_groups.js kira/scripts/agent-groups.js
process.env.KIRA_TEST='1';
const assert=require('assert');
const {sync, DESCRIPTION}=require(process.argv[2]);
function mock(){
  const roles={USER:{name:'USER',permissions:{AGENTS:{USE:true}}}, ADMIN:{name:'ADMIN',permissions:{}}, fremd:{name:'fremd',description:'anders'}};
  const configs={}; const calls=[];
  return {roles,configs,calls,
    getRoleByName:async n=>roles[n]||null,
    createRoleByName:async r=>{ if(roles[r.name]) throw new Error('dup'); roles[r.name]={...r}; calls.push('create '+r.name); return r;},
    updateRoleByName:async (n,u)=>{Object.assign(roles[n],u); calls.push('update '+n);},
    deleteRoleByName:async n=>{delete roles[n]; calls.push('delrole '+n);},
    upsertConfig:async (t,id,model,ov)=>{assert.equal(t,'role');assert.equal(model,'Role'); configs[id]=ov; calls.push('cfg '+id);},
    tombstoneConfigField:async (t,id,model,paths)=>{assert.equal(model,'Role'); (configs[id]=configs[id]||{}).tomb=paths; calls.push('tomb '+id+' '+paths);},
    findConfigByPrincipal:async (t,id)=>configs[id]||null,
    deleteConfig:async (t,id)=>{delete configs[t==='user'?'user:'+id:id]; calls.push('delcfg '+t+' '+id);},
    agents:{agent_img:{id:'agent_img',provider:'Bifrost',model:'anthropic/claude-sonnet-5-5'}},
    getAgent:async q=>m_agents[q.id]||null,
    updateAgent:async (q,u,o)=>{assert.ok(o&&o.skipVersioning); Object.assign(m_agents[q.id],u); calls.push('agent '+q.id+' '+u.provider);},
  };
}
let m_agents={};
const L=[]; const log=l=>L.push(l);
const spec=n=>({name:n,label:n,preset:{endpoint:'Bifrost',model:'x'}});
(async()=>{
 const m=mock(); m_agents=m.agents;
 // 1. switch on
 await sync(m,{enabled:true,roles:{'kira-users-it':[spec('kira'),spec('code')],'kira-users':[spec('kira')]},endpoint:'Bifrost',remove:[]},log);
 assert.deepEqual(Object.keys(m.configs).sort(),['USER','kira-users','kira-users-it']);
 assert.ok(m.calls.includes('tomb USER endpoints.custom["Bifrost"],modelSpecs.list'));
 assert.equal(m.roles['kira-users-it'].description,DESCRIPTION);
 assert.deepEqual(m.roles['kira-users-it'].permissions,{...m.roles.USER.permissions,RUN_CODE:{USE:false}});
 assert.equal(m.configs['kira-users-it'].modelSpecs.list.length,2);
 // 2. again (idempotent) + a group removed
 await sync(m,{enabled:true,roles:{'kira-users':[spec('kira')]},endpoint:'Bifrost',remove:['kira-users-it','fremd']},log);
 assert.ok(!m.roles['kira-users-it'] && !m.configs['kira-users-it']);
 assert.ok(m.roles.fremd, 'fremde Rolle bleibt');
 assert.ok(m.calls.includes('update kira-users'));
 // 3. switch off
 await sync(m,{enabled:false,remove:['kira-users']},log);
 assert.deepEqual(Object.keys(m.configs),[]);
 assert.ok(!m.roles['kira-users']); assert.ok(m.roles.USER && m.roles.ADMIN);
 // 4. reserved name
 await assert.rejects(()=>sync(mock(),{enabled:true,roles:{admin:[spec('kira')]},endpoint:'Bifrost'},log),/reserved/);
 // 4b. plan without endpoint
 await assert.rejects(()=>sync(mock(),{enabled:true,roles:{},remove:[]},log),/endpoint/);
 // 5. USER missing
 const m5=mock(); delete m5.roles.USER; await assert.rejects(()=>sync(m5,{enabled:true,roles:{},endpoint:'Bifrost'},log),/USER/);
 // 6. builder groups: CREATE for group roles, all endpoints hidden for USER, image agent moved
 const m6=mock(); m_agents=m6.agents;
 const img={id:'agent_img',endpoint:'Bild-Agent',model:'anthropic/claude-sonnet-5-5'};
 await sync(m6,{enabled:true,roles:{'kira-users':[spec('kira')]},endpoint:'Bifrost',endpoints:['Bifrost','Bild-Agent','Eigene Agenten (Haiku, Sonnet)'],
   builders:{'kira-builder':{endpoint:'Eigene Agenten (Haiku, Sonnet)',models:['a/b']}},image_agent:img,builder_priority:137,remove:[]},log,
   {findManaged:async()=>[{principalId:'x1'}]});
 assert.equal(m6.roles['kira-users'].permissions.AGENTS.CREATE,true);
 assert.equal(m6.roles.USER.permissions.AGENTS.CREATE,undefined,'USER unveraendert');
 assert.ok(m6.calls.includes('tomb USER endpoints.custom["Bifrost"],endpoints.custom["Bild-Agent"],endpoints.custom["Eigene Agenten (Haiku, Sonnet)"],modelSpecs.list'));
 assert.equal(m6.agents.agent_img.provider,'Bild-Agent');
 assert.deepEqual(m6.agents.agent_img.tools,['image_gen_oai'],'Bild-Tool ergaenzt');
 assert.ok(!m6.calls.some(c=>c.startsWith('delcfg user')),'Builder-Profile bleiben, solange Builder-Gruppen existieren');
 const n=m6.calls.length; await sync(m6,{enabled:true,roles:{'kira-users':[spec('kira')]},endpoint:'Bifrost',builders:{},image_agent:img,builder_priority:137,remove:[]},log,{findManaged:async()=>[{principalId:'x1'}]});
 assert.ok(!m6.calls.slice(n).some(c=>c.startsWith('agent ')),'Bild-Agent nicht erneut geaendert');
 assert.ok(!m6.calls.includes('delcfg user x1'),'per-user profiles stay with agents per group (builder-sync.py decides who needs one)');
 assert.equal(m6.roles['kira-users'].permissions.AGENTS.CREATE,undefined);
 // 6b. image tool removed in the UI -> added again, other tools stay
 m6.agents.agent_img.tools=['web_search'];
 await sync(m6,{enabled:false,roles:{},endpoint:'Bifrost',builders:{},image_agent:img,builder_priority:137,remove:[]},log,{findManaged:async()=>[{principalId:'x1'}]});
 assert.ok(m6.calls.includes('delcfg user x1'),'agents per group off: profiles removed');
 assert.deepEqual(m6.agents.agent_img.tools,['web_search','image_gen_oai']);
 assert.equal(m6.agents.agent_img.provider,'Bild-Agent');
 // 7. permissions from librechat.yaml instead of a copy of USER; "+" only for ADMIN
 const m7=mock(); m_agents=m7.agents; m7.roles.USER.permissions.BOOKMARKS={USE:true}; m7.roles.USER.permissions.MULTI_CONVO={USE:true};
 m7.roles.ADMIN.permissions=m7.roles.ADMIN.permissions||{}; m7.roles.ADMIN.permissions.MULTI_CONVO={USE:false};
 await sync(m7,{enabled:true,roles:{'kira-users':[spec('kira')]},endpoint:'Bifrost',remove:[],
   role_permissions:{BOOKMARKS:{USE:false},MULTI_CONVO:{USE:false},AGENTS:{USE:true,CREATE:false}},
   system_permissions:{USER:{MULTI_CONVO:{USE:false}},ADMIN:{MULTI_CONVO:{USE:true}}}},log);
 assert.equal(m7.roles['kira-users'].permissions.BOOKMARKS.USE,false);
 assert.equal(m7.roles['kira-users'].permissions.MULTI_CONVO.USE,false);
 assert.equal(m7.roles.USER.permissions.MULTI_CONVO.USE,false);
 assert.equal(m7.roles.ADMIN.permissions.MULTI_CONVO.USE,true);
 const n7=m7.calls.length; await sync(m7,{enabled:true,roles:{'kira-users':[spec('kira')]},endpoint:'Bifrost',remove:[],
   system_permissions:{USER:{MULTI_CONVO:{USE:false}},ADMIN:{MULTI_CONVO:{USE:true}}}},log);
 assert.ok(!m7.calls.slice(n7).includes('update USER') && !m7.calls.slice(n7).includes('update ADMIN'),'idempotent');
 console.log('all tests ok\n'+L.join('\n'));
})().catch(e=>{console.error('FAILED',e);process.exit(1)});
