/* Build pinned browser assets with upstream code; no network at runtime. */
import fs from 'node:fs/promises';
import path from 'node:path';
import {fileURLToPath, pathToFileURL} from 'node:url';
import crypto from 'node:crypto';

const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'..');
const scratch=path.join(root,'work','ui-build');
const modules=path.join(scratch,'node_modules');
const ui=path.join(root,'server','ui');
const manifest={private:true,dependencies:{'@modelcontextprotocol/sdk':'1.32.2',esbuild:'0.28.2',dompurify:'3.4.17',vivus:'0.4.6'}};
await fs.mkdir(scratch,{recursive:true});
if(!process.argv.includes('--build')) {
  await fs.writeFile(path.join(scratch,'package.json'),JSON.stringify(manifest,null,2)+'\n');
  const existingLock=path.join(ui,'package-lock.json');
  try{await fs.copyFile(existingLock,path.join(scratch,'package-lock.json'));}catch(e){if(e.code!=='ENOENT')throw e;}
  console.log('Prepared work/ui-build. Install with npm ci (or npm install for the first lock), then run node scripts/build_ui.mjs --build.');
  process.exit(0);
}
const {build}=await import(pathToFileURL(path.join(modules,'esbuild','lib','main.js')));
const vivus=await fs.readFile(path.join(modules,'vivus','dist','vivus.min.js'),'utf8');
await fs.writeFile(path.join(ui,'src','vivus-source.js'),'// Unmodified Vivus 0.4.6 MIT source, embedded for the isolated SVG frame.\nexport default '+JSON.stringify(vivus)+';\n');
for(const name of ['studio','replay']) await build({entryPoints:[path.join(ui,'src',name+'.js')],bundle:true,platform:'browser',target:['es2022'],format:'iife',minify:true,legalComments:'inline',outfile:path.join(ui,name+'.js'),nodePaths:[modules]});
await fs.copyFile(path.join(scratch,'package-lock.json'),path.join(ui,'package-lock.json'));
await fs.writeFile(path.join(ui,'package.json'),JSON.stringify(manifest,null,2)+'\n');
const licenses=path.join(ui,'licenses');await fs.mkdir(licenses,{recursive:true});
const notice=['Vendored browser assets; no CDN or browser build dependency at runtime.'];
// Copy every installed package license, including SDK transitive dependencies.
const lock=JSON.parse(await fs.readFile(path.join(scratch,'package-lock.json'),'utf8'));
for(const [key,value] of Object.entries(lock.packages)) {
  if(!key || key.includes('node_modules/@esbuild/'))continue;
  const directory=path.join(scratch,key);
  let names;try{names=await fs.readdir(directory);}catch(e){if(e.code==='ENOENT')continue;throw e;}
  const pkg=JSON.parse(await fs.readFile(path.join(directory,'package.json'),'utf8'));
  const found=names.filter(name=>/^(licen[cs]e|copying|notice)([.\-_]|$)/i.test(name));
  if(!found.length && key!=='node_modules/esbuild')throw new Error('Missing license: '+key);
  for(const name of found) {
    if(!(await fs.stat(path.join(directory,name))).isFile())continue;
    await fs.copyFile(path.join(directory,name),path.join(licenses,pkg.name.replaceAll('/','_')+'-'+name));
  }
  notice.push(`${pkg.name}@${pkg.version} | ${typeof pkg.license==='object'?JSON.stringify(pkg.license):pkg.license} | ${value.integrity||'local'}`);
}
await fs.writeFile(path.join(ui,'THIRD-PARTY.txt'),notice.join('\n')+'\n');
const hashes={};for(const name of ['studio.js','replay.js','package-lock.json'])hashes[name]=crypto.createHash('sha256').update(await fs.readFile(path.join(ui,name))).digest('hex');
console.log(JSON.stringify({built:hashes,licenses:notice.length-1}));
