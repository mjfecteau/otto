"""Prepare a narrow chat fix for the original Mac engine; never edits a live home.

The operator must review, test and install the prepared agent and conversation.py.
Only the exact historical agent revision is supported to preserve other changes.
"""
import argparse,hashlib
from pathlib import Path

SUPPORTED='6c9abe7ec7ee340d5da0c0557a8ce35fe6935ad57c9340aca8a95d9f5cf64615'

def prepare(source):
    if hashlib.sha256(source.encode()).hexdigest()!=SUPPORTED:
        raise ValueError('Unsupported or modified legacy engine; inspect it before backporting')
    source=source.replace('import tools as toolmod\n','import tools as toolmod\nimport conversation\n',1)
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
    source=source.replace('    timeout_noted = False\n','    timeout_noted = False\n    chat_retries = 0\n',1)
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
    compile(source,'prepared-agent.py','exec')
    return source

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--legacy-agent',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    args=p.parse_args()
    if args.output.resolve()==args.legacy_agent.resolve():p.error('Prepare outside the live installation')
    result=prepare(args.legacy_agent.read_text(encoding='utf-8'))
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(result,encoding='utf-8')
    print('Prepared legacy conversational routing; live installation unchanged.')
