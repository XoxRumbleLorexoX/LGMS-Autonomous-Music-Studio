// Exercise the actual vendor function with a simulated clock and file-size API.
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {stripTypeScriptTypes} from "node:module";
import vm from "node:vm";

const source = readFileSync(new URL("./vendor/visualfart/src/tools/export.ts", import.meta.url),"utf8");
const body = source.slice(source.indexOf("async function waitForExport"), source.indexOf("export function registerExportTools"));
const code = stripTypeScriptTypes(body);
async function scenario(values, deadline, expected) {
  let now = 0;
  const context = {Date: {now: () => now}, sleep: async ms => {now += ms;},
    fileSize: async path => values[path][now / 1500] ?? null};
  const poll = vm.runInNewContext(code + "\nwaitForExport", context);
  const actual = await poll(Object.keys(values), deadline);
  assert.deepEqual(JSON.parse(JSON.stringify(actual)), expected);
  assert.ok(now <= deadline);
  return now;
}
assert.equal(await scenario({a:[1,2,3,3]},5000,{path:"a",size:3}),4500);
assert.equal(await scenario({a:[3,null,3,3]},5000,{path:"a",size:3}),4500);
assert.equal(await scenario({a:[],b:[0,12,12]},5000,{path:"b",size:12}),3000);
assert.equal(await scenario({a:[],b:[0,0,0]},3300,null),3300);
assert.equal(await scenario({a:[1,1]},100,null),100);
console.log("5 export polling cases passed");
