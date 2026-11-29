// node tests/librechat/validate.js <librechat.yaml> – exit 1 if LibreChat's schema rejects the file.
// Version of librechat-data-provider (package.json): the one matching LIBRECHAT_TAG in kira/versions.env.example.
const fs = require('fs');
const yaml = require('js-yaml');
const { configSchema } = require('librechat-data-provider');

const cfg = yaml.load(fs.readFileSync(process.argv[2], 'utf8'));
const r = configSchema.strict().safeParse(cfg);
if (!r.success) {
  console.log('INVALID ' + process.argv[2]);
  console.log(JSON.stringify(r.error.issues, null, 1));
  process.exit(1);
}
console.log(`valid: ${r.data.modelSpecs.list.length} model specs`);
