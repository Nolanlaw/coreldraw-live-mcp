"""Run the existing FastMCP HTTP transport once, shared by Codex and DSH."""
import os
import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
for key, value in {'COREL_CORELDRAW_APP_NAME':'CorelDRAW.Application.21',
    'COREL_ATTACH_POLICY':'attach_or_launch', 'COREL_TOOL_PROFILE':'compact',
    'COREL_JOURNAL':str(ROOT/'output/events.sqlite3'), 'COREL_OUTPUT_ROOT':str(ROOT/'output')}.items():
    os.environ.setdefault(key,value)
sys.path.insert(0,str(ROOT/'server'))
from server import main
if __name__=='__main__':main()
