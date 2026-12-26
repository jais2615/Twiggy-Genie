// node edge/build.mjs > worker/index.js in an ESM Worker checkout
import { readFileSync } from "node:fs";
const read = file => readFileSync(new URL(file,import.meta.url),"utf8");
process.stdout.write(read("worker.mjs")+"\nconst page = "+JSON.stringify(read("../index.html"))+";\n");
