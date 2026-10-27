"""Add only this loopback MCP endpoint to native Codex and DSH configs.

Preview by default; --apply writes with a compare-before-replace check and
preserves the original files for rollback. Existing models/providers stay put.
"""
import argparse
import hashlib
import json
import os
import tempfile
import tomllib
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
BEGIN='# BEGIN coreldraw-local managed endpoint'
END='# END coreldraw-local managed endpoint'

def sha(data):return hashlib.sha256(data).hexdigest()

def atomic_replace(path,before,after):
    if path.read_bytes()!=before:raise RuntimeError(f'Config changed concurrently: {path}')
    fd,name=tempfile.mkstemp(prefix='.corel-config-',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as stream:
            stream.write(after);stream.flush();os.fsync(stream.fileno())
        if path.read_bytes()!=before:raise RuntimeError('Config changed during preparation')
        os.replace(name,path)
        if path.read_bytes()!=after:raise RuntimeError('Config readback mismatch')
    finally:Path(name).unlink(missing_ok=True)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply',action='store_true')
    args=parser.parse_args()
    configs=[('codex',Path.home()/'.codex/config.toml',ROOT/'integrations/codex.toml'),
             ('dsh',Path.home()/'.dsh/profiles/desktop/cordis.patch.yml',ROOT/'integrations/dsh.patch.yml')]
    receipt=[]
    for name,path,fragment in configs:
        before=path.read_bytes();text=before.decode('utf-8-sig')
        if BEGIN in text:
            if fragment.read_text(encoding='utf-8').strip() not in text:raise RuntimeError('Existing managed endpoint differs')
            receipt.append({'host':name,'already_configured':True,'sha256':sha(before)})
            continue
        if name=='codex':
            old=tomllib.loads(text)
            if 'coreldraw_local' in old.get('mcp_servers',{}):raise RuntimeError('MCP name already owned by another definition')
        elif 'id: mcp-coreldraw-local' in text:
            raise RuntimeError('DSH plugin ID already exists')
        block='\n\n'+BEGIN+'\n'+fragment.read_text(encoding='utf-8').rstrip()+'\n'+END+'\n'
        after=before+block.encode('utf-8')
        if name=='codex':
            new=tomllib.loads(after.decode('utf-8-sig'))
            endpoint=new['mcp_servers'].pop('coreldraw_local')
            assert endpoint['url']=='http://127.0.0.1:18765/mcp' and new==old
        item={'host':name,'path':str(path),'before':sha(before),'after':sha(after),'only_endpoint_added':True}
        if args.apply:
            recovery=ROOT/'output/recovery/host-config-before'
            recovery.mkdir(parents=True,exist_ok=True)
            backup=recovery/(name+path.suffix)
            with backup.open('xb') as stream:stream.write(before)
            atomic_replace(path,before,after)
            item['rollback_original']=str(backup)
        receipt.append(item)
    if args.apply:
        (ROOT/'evidence/integration').mkdir(parents=True,exist_ok=True)
        # This file was created by this task and contains only the old stdio
        # endpoint. Replace it with the shared native HTTP definition.
        project=ROOT/'.codex/config.toml'
        project.write_text((ROOT/'integrations/codex.toml').read_text(encoding='utf-8'),encoding='utf-8')
        (ROOT/'evidence/integration/host-configuration.json').write_text(json.dumps(receipt,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'applied':args.apply,'changes':receipt},ensure_ascii=False,indent=2))

if __name__=='__main__':main()
