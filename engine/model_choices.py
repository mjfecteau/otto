"""Public, explicitly configured local model choices; contains no credentials."""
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

def valid_override(cfg,brain,model):
    return model is None or (isinstance(model,str) and brain=='local' and model in {c['model'] for c in local_choices(cfg)})
