// node tests/librechat/merge.js <librechat.yaml> <agent-groups.json> < cases.json – exit 1 if a case fails.
// Merges the profile of a role (agent-groups.js) and of a user (builder-sync.py) into librechat.yaml with LibreChat's
// own code and compares what that user gets. Versions (package.json): those matching LIBRECHAT_TAG in
// kira/versions.env.example.
//   cases.json: [{"name", "role": "<group>" | null, "list": [model specs of the user profile] | null,
//                 "expect": ["<agent>@<endpoint>", …], "without": ["<endpoint the user must not have>", …]}]
const fs = require('fs');
const yaml = require('js-yaml');
const { AppService, mergeConfigOverrides } = require('@librechat/data-schemas');

(async () => {
  const base = await AppService({ config: yaml.load(fs.readFileSync(process.argv[2], 'utf8')) });
  const plan = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
  const cases = JSON.parse(fs.readFileSync(0, 'utf8'));
  let failed = 0;
  for (const c of cases) {
    const layers = [];
    if (c.role) {
      // as agent-groups.js writes it: the agent list of the role, minus the endpoints hidden for it
      layers.push({
        principalType: 'role', principalId: c.role, priority: 0,
        overrides: { modelSpecs: { list: plan.roles[c.role] } },
        tombstones: ((plan.hidden_endpoints || {})[c.role] || []).map((e) => `endpoints.custom[${JSON.stringify(e)}]`),
      });
    }
    if (c.list) {
      layers.push({ principalType: 'user', principalId: 'user', priority: plan.builder_priority, overrides: { modelSpecs: { list: c.list } } });
    }
    const merged = mergeConfigOverrides(base, layers);
    const got = ((merged.modelSpecs || {}).list || []).map((s) => `${s.name}@${s.preset.endpoint}`);
    const endpoints = ((merged.endpoints || {}).custom || []).map((e) => e.name);
    const leaked = (c.without || []).filter((e) => endpoints.includes(e));
    const ok = JSON.stringify(got) === JSON.stringify(c.expect) && !leaked.length && merged.modelSpecs.enforce === true;
    console.log(`${ok ? 'ok    ' : 'FAILED'} ${c.name}`);
    if (!ok) {
      failed = 1;
      console.log(`  expected ${JSON.stringify(c.expect)}\n  got      ${JSON.stringify(got)}\n  endpoints ${JSON.stringify(endpoints)}, enforce ${merged.modelSpecs.enforce}`);
    }
  }
  process.exit(failed);
})().catch((err) => { console.error(err); process.exit(1); });
