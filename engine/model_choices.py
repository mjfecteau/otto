"""Public, explicitly configured local/frontier model choices; contains no credentials."""
import re

def local_choices(cfg):
    default=cfg['brains']['local']['model']
    choices=[{'model':default,'label':'Default local model','description':'MSI preferred; Mac fallback when unavailable.'}]
    for item in cfg.get('local_model_options',[]):
        if not isinstance(item,dict):continue
        model=item.get('model')
        if not isinstance(model,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:/-]{0,179}',model):continue
        choice={'model':model,'label':str(item.get('label') or model)[:80],'description':str(item.get('description') or '')[:180]}
        if model==default:choices[0]=choice
        elif model not in {c['model'] for c in choices}:choices.append(choice)
    return choices

def frontier_models(cfg):
    """Selectable frontier model names: the configured everyday/hard
    models plus text-usable registry entries (frontier_models).
    Realtime-reserved entries refuse the text APIs and are excluded.
    Falls back to the registry defaults on an older config with no
    frontier_models block, mirroring model_registry."""
    models=set()
    frontier=(cfg.get('brains') or {}).get('frontier') or {}
    for key in ('model','model_hard'):
        if isinstance(frontier.get(key),str) and frontier[key]:models.add(frontier[key])
    entries=cfg.get('frontier_models') or (cfg.get('brains') or {}).get('frontier_models') or []
    for entry in entries:
        if not isinstance(entry,dict):continue
        if entry.get('role')=='realtime-reserved':continue
        model=entry.get('model')
        if isinstance(model,str) and model:models.add(model)
    if not models:models={'gpt-6.2-sol','gpt-6.3-astra','gpt-6.2-astra'}
    return models

def valid_override(cfg,brain,model):
    if model is None:return True
    if not isinstance(model,str):return False
    if brain=='local':return model in {c['model'] for c in local_choices(cfg)}
    if brain=='frontier':return model in frontier_models(cfg)
    return False
