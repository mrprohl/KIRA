// Code execution per group (RUN_CODE) in kira/scripts/agent-groups.js.
// node tests/js/test_run_code.js kira/scripts/agent-groups.js
process.env.KIRA_TEST='1';
const assert=require('assert');
const {sync}=require(process.argv[2]);
const roles={USER:{name:'USER',permissions:{AGENTS:{USE:true},RUN_CODE:{USE:true}}}};
const m={getRoleByName:async n=>roles[n]||null, createRoleByName:async r=>{roles[r.name]=r}, updateRoleByName:async(n,u)=>{roles[n]={...roles[n],...u}},
 upsertConfig:async()=>{}, tombstoneConfigField:async()=>{}, findConfigByPrincipal:async()=>null, deleteConfig:async()=>{}};
const plan={enabled:true,endpoint:'Bifrost',endpoints:['Bifrost'],roles:{'g-code':[{name:'kira',executeCode:true}],'g-office':[{name:'minutes',executeCode:false}],'g-switch':[{name:'kira',executeCode:false}],'g-off':[{name:'kira',executeCode:true}]},role_code:{'g-switch':true,'g-off':false},role_permissions:{RUN_CODE:{USE:true}}};
(async()=>{ await sync(m,plan,()=>{},{});
 assert.equal(roles['g-code'].permissions.RUN_CODE.USE,true); assert.equal(roles['g-office'].permissions.RUN_CODE.USE,false);

 // role_code decides where the agent list of the role does not (GUARD_EXEMPT_GROUP without agents of its own)
 assert.equal(roles['g-switch'].permissions.RUN_CODE.USE,true); assert.equal(roles['g-off'].permissions.RUN_CODE.USE,false);
 assert.equal(roles.USER.permissions.RUN_CODE.USE,true,'USER unchanged'); console.log('RUN_CODE per group ok');})().catch(e=>{console.error('FAILED',e);process.exit(1)});
