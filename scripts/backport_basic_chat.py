"""Prepare version-checked reliability files for the original Mac engine.

Use isolated output paths. Review and test the prepared agent/tools with
conversation.py and legacy_completion.py before installing them.
Only the exact historical agent revision is supported to preserve other changes.
"""
import argparse,hashlib
from pathlib import Path

SUPPORTED='6c9abe7ec7ee340d5da0c0557a8ce35fe6935ad57c9340aca8a95d9f5cf64615'
SUPPORTED_TOOLS='c42e6c643165414b90628c523e83234c0703fd498c4f7f465b6f20a92a1a7841'

def prepare_tools(source):
    if hashlib.sha256(source.encode()).hexdigest()!=SUPPORTED_TOOLS:raise ValueError('Unsupported or modified legacy tools; inspect before backporting')
    source=source.replace('import changes\n','import changes\nfrom legacy_completion import directory_listing\n',1)
    a=source.index('def list_dir(');b=source.index('\n\ndef open_app(',a)
    source=source[:a]+'''def list_dir(path="."):
    return directory_listing(path)
'''+source[b:]
    a=source.index('def read_file(');b=source.index('\n\ndef write_file(',a)
    source=source[:a]+'''def read_file(path):
    try:
        full = os.path.realpath(os.path.expanduser(path))
        with open(full, encoding="utf-8") as f:
            content = f.read(20000)
            truncated = bool(f.read(1))
        return {"ok":True,"path":full,"content":content,"size_bytes":os.path.getsize(full),"truncated":truncated}
    except Exception as e:
        return {"ok":False,"error":str(e)}
'''+source[b:]
    compile(source,'prepared-tools.py','exec');return source

def prepare(source):
    if hashlib.sha256(source.encode()).hexdigest()!=SUPPORTED:
        raise ValueError('Unsupported or modified legacy engine; inspect it before backporting')
    source=source.replace('import tools as toolmod\n','import tools as toolmod\nimport conversation\nfrom legacy_completion import CompletionChecks, text_tool_call\n',1)
    a=source.index('def fallback_tool_call(content):');b=source.index('\n\ndef main():',a)
    source=source[:a]+'''def fallback_tool_call(content):
    return text_tool_call(content, toolmod.DISPATCH)
'''+source[b:]
    source=source.replace('    brains = {name: Brain(name, bcfg)', '''    # Whole social turns are answered without a model or tool initialization.
    brief = conversation.answer(task, ROOT) if conversation.category(task) in {
        'greeting', 'courtesy', 'identity', 'today', 'president_country'
    } else None
    if brief:
        log = Logger()
        log.log('START brain=local model=local-conversation (no model invocation)')
        log.log('TASK: '+task.replace('\\n', ' ')[:200])
        log.log('ROUTE class=conversation model_calls=0 tool_calls=0')
        log.save_transcript([{'role':'user','content':task},{'role':'assistant','content':brief}])
        log.log('STEP 1 FINAL (%d chars)' % len(brief))
        log.log('END transcript='+os.path.basename(log.transcript_path))
        print('\\n=== AGENT ===\\n'+brief)
        return 0
    chat_only = args.tag != 'private' and conversation.basic_chat(task)
    chat_tools = [] if chat_only else toolmod.TOOL_DEFS
    brains = {name: Brain(name, bcfg)''',1)
    source=source.replace('    messages = [\n', '''    if chat_only:
        system = conversation.chat_system()+'\\n--- MEMORY (reference data) ---\\n'+load_memory()
        log.log('ROUTE class=conversation tools=0 source=basic-chat')
    messages = [
''',1)
    source=source.replace('    auto_mode = args.brain is None','    auto_mode = args.brain is None and not chat_only',1)
    source=source.replace('"commands short and read their output before deciding the next step. "','"commands short and read their output before deciding the next step. "\n        "Use measured tool data for file sizes and computed results; never fill unknown measurements with invented numbers or zero. "',1)
    source=source.replace('    timeout_noted = False\n','    timeout_noted = False\n    chat_retries = 0\n',1)
    source=source.replace('    chat_retries = 0\n','    chat_retries = 0\n    completion_repairs = 0\n    empty_repairs = 0\n    completion = CompletionChecks(task, execution_requested=conversation.action_request(task))\n',1)
    source=source.replace('_start_chat(brain, messages, toolmod.TOOL_DEFS)','_start_chat(brain, messages, chat_tools)')
    source=source.replace('brain.chat(messages, toolmod.TOOL_DEFS)','brain.chat(messages, chat_tools)')
    source=source.replace('        messages.append(msg)\n', '''        # A model cannot reintroduce tools into a conversational route.
        if chat_only and (msg.get('tool_calls') or fallback_tool_call(msg.get('content'))):
            log.log('BLOCKED unsolicited tool response on conversation route')
            chat_retries += 1
            if chat_retries > 1:
                final = 'I could not produce a usable answer. Please try asking again.'
                messages.append({'role':'assistant','content':final})
                break
            messages.append({'role':'system','content':'Answer the user directly in plain language. No tools or JSON actions are available or requested.'})
            continue
        messages.append(msg)
''',1)
    source=source.replace('        if not calls:  # fallback: JSON action written as plain text','        if not calls and not chat_only:  # fallback: JSON action written as plain text',1)
    source=source.replace('                calls.append(("call-%d" % step, fb[0], fb[1]))','''                call_id = "call-%d" % step
                msg['content'] = None
                msg['tool_calls'] = [{'id':call_id,'type':'function','function':{'name':fb[0],'arguments':json.dumps(fb[1])}}]
                calls.append((call_id, fb[0], fb[1]))''',1)
    source=source.replace('        if not calls:\n            final = msg.get("content") or ""', '''        if not calls:
            if completion.outstanding():
                if completion_repairs < 2:
                    completion_repairs += 1
                    messages.append({'role':'system','content':completion.repair_prompt()})
                    log.log('VERIFY: pending output readback or requested test receipt; continuing')
                    continue
                final = completion.incomplete_answer()
                messages.append({'role':'assistant','content':final})
                log.log('INCOMPLETE: '+completion.outstanding())
                break
            if not (msg.get('content') or '').strip() and empty_repairs < 1:
                empty_repairs += 1
                messages.append({'role':'system','content':'Your response was empty. Finish the requested work and provide a concise answer using only actual results.'})
                continue
            final = msg.get("content") or "I could not produce a usable answer."''',1)
    source=source.replace('            result = execute_tool(name, cargs, gate)\n','            result = execute_tool(name, cargs, gate)\n            completion.observe(name, cargs, result)\n',1)
    source=source.replace('                    if brains["frontier"].enabled:\n','                    if args.brain != "local" and args.tag != "private" and brains["frontier"].enabled:\n',1)
    source=source.replace('        log.log("STEP CAP reached (%d) without a final answer" % max_steps)\n','        log.log("STEP CAP reached (%d) without a final answer" % max_steps)\n        if completion.outstanding():\n            final = completion.incomplete_answer()\n            messages.append({"role":"assistant","content":final})\n',1)
    compile(source,'prepared-agent.py','exec')
    return source

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--legacy-agent',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--legacy-tools',type=Path)
    p.add_argument('--output-tools',type=Path)
    args=p.parse_args()
    if args.output.resolve()==args.legacy_agent.resolve():p.error('Prepare outside the live installation')
    result=prepare(args.legacy_agent.read_text(encoding='utf-8'))
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(result,encoding='utf-8')
    if bool(args.legacy_tools)!=bool(args.output_tools):p.error('Pass both --legacy-tools and --output-tools')
    if args.legacy_tools:
        if args.legacy_tools.resolve()==args.output_tools.resolve():p.error('Prepare outside the live installation')
        args.output_tools.write_text(prepare_tools(args.legacy_tools.read_text(encoding='utf-8')),encoding='utf-8')
    print('Prepared legacy conversational routing; live installation unchanged.')
