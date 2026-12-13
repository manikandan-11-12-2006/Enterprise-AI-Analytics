const fs = require("fs");
const path = require("path");
const { createRequire } = require("module");

const seedScript = path.resolve(__dirname, "..", "cube_core", "scripts", "seed_duckdb.js");
const targetDb = path.resolve(__dirname, "data", "automotive_synthetic_playground.duckdb");
const req = createRequire(seedScript);

let code = fs.readFileSync(seedScript, "utf8");
code = code.replace(
  /const DB_PATH = .*;/,
  `const DB_PATH = ${JSON.stringify(targetDb)};`
);

new Function("require", "__dirname", "__filename", code)(
  req,
  path.dirname(seedScript),
  seedScript
);
