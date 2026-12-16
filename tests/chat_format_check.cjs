const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const src=fs.readFileSync('miniapp_static/app.js','utf8');
const context=vm.createContext({});
vm.runInContext(src.split('\n')[0]+'\n'+src.match(/const esc=.*?;const pct=/)[0].replace(';const pct=',';'),context);
assert.equal(vm.runInContext('formatChat("**Разбор** <img>")',context),'<strong>Разбор</strong> &lt;img&gt;');
assert.equal(vm.runInContext('formatChat("Ты: привет")',context),'Ты: привет');
console.log('Chat formatting regression passed');
