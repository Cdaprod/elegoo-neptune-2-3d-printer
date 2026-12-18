import {readFile} from 'node:fs/promises';
import assert from 'node:assert/strict';
import test from 'node:test';
const source=await readFile(new URL('../src/mks_wifi_bridge/static/fabrication_plate_state.js',import.meta.url),'utf8');
const {plateSelection,matchingSources,focusMessage,fetchPlateInventory}=await import('data:text/javascript;base64,'+Buffer.from(source).toString('base64'));
const a='a'.repeat(64),b='b'.repeat(64);
test('exact package and plate selection',()=>{
 const selection=plateSelection(a,2);
 assert.deepEqual(selection,{packageSha:a,plateId:'2'});
 assert.ok(Object.isFrozen(selection));
 assert.equal(plateSelection(a,101),null);
 assert.equal(plateSelection('invalid',2),null);
 const item={source_packages:[{source_sha256:b,plate:2},{source_sha256:a,plate:1},{source_sha256:a,plate:2}]};
 assert.deepEqual(matchingSources(item,selection),[item.source_packages[2]]);
 assert.deepEqual(focusMessage(selection),{type:'neptune:focus-package',sha256:a,plate:'2'});
});
test('reject inventory from another package',async()=>{
 const original=globalThis.fetch;
 try{
  globalThis.fetch=async()=>({ok:true,json:async()=>({package_sha:b,plates:[]})});
  await assert.rejects(fetchPlateInventory(plateSelection(a)),/identity mismatch/);
 }finally{globalThis.fetch=original;}
});
