"""Check the installed Claude Code backend without modifying player conversations."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'app/server'))
from chat import find_claude
from reply_format import parse_reply

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--character',default='gpt',choices=['claude','deepseek','gemini','gpt','grok'])
    args=parser.parse_args()
    config=json.loads((ROOT/'app/config.json').read_text(encoding='utf-8')) if (ROOT/'app/config.json').exists() else {}
    exe=find_claude(config.get('claude_path'))
    if not exe:
        raise RuntimeError('Claude Code not installed')
    persona=(ROOT/'characters'/args.character/'persona.md').read_text(encoding='utf-8')
    mode=(ROOT/'.claude/skills/ai-story/talk-mode.md').read_text(encoding='utf-8')
    env={k:v for k,v in os.environ.items() if not k.startswith('CLAUDE') and k!='ANTHROPIC_BASE_URL'}
    command=[exe,'-p','--output-format','json','--tools','','--system-prompt',mode+'\n'+persona,
             '--permission-mode','default','--strict-mcp-config','--mcp-config','{"mcpServers":{}}',
             '--no-session-persistence']
    model=config.get('talk_model') or config.get('chat_model')
    if model:
        command+=['--model',model]
    try:
        result=subprocess.run(command,input='這是播放器連線測試。請以角色名字打招呼，只回一個簡短的情緒、日文、繁體中文區塊。',
            cwd=ROOT,env=env,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=60,
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    except subprocess.TimeoutExpired:
        print('Claude response timed out. Check network access and Claude Code login.',file=sys.stderr)
        return 1
    if result.returncode:
        print(result.stderr[-1000:] or result.stdout[-1000:],file=sys.stderr)
        return 1
    data=json.loads(result.stdout)
    reply=parse_reply(data.get('result',''),True)
    if data.get('is_error') or not reply.get('lines'):
        print(data.get('result','No spoken blocks'),file=sys.stderr)
        return 1
    report={'backend':'Claude Code','character':args.character,'spoken_blocks':len(reply['lines']),
            'subtitle':reply['text'],'api_error':False}
    (ROOT/'validation').mkdir(exist_ok=True)
    (ROOT/'validation/chat_backend.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False))
    return 0

if __name__=='__main__':
    raise SystemExit(main())
