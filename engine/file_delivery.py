"""Artifact output intent and explicit extra-save requests; no file operations."""
import re
def requested_kind(task):
    pdf=bool(re.search(r'\b(?:as|to|into)\s+(?:a\s+)?pdf\b|\b(?:create|make|generate|produce|export|write)\b(?:(?!\bfrom\b).){0,100}\bpdf\b',task,re.I|re.S))
    if pdf:return 'document.pdf'
    if re.search(r'\b(?:create|make|build|generate|construct|convert)\b.*\b(?:powerpoint|pptx|slides?|presentation)\b',task,re.I|re.S):return 'presentation.pptx'
    if re.search(r'\b(?:draft|write|create|make|build|generate)\b.*\b(?:paper|research report)\b',task,re.I|re.S):return 'paper.docx'
    return None

def extra_save_requested(task):
    for clause in re.split(r'[;\n]|(?<=[.!?])\s+|\b(?:and|but)\b',task,flags=re.I):
        if re.search(r'\b(?:not|never|without|no)\b|don[’\']t',clause,re.I):continue
        if re.search(r'\b(?:save|download|copy|write|export|place|create)\b',clause,re.I) and re.search(r'\b(?:Desktop|Downloads|Documents|folder|directory)\b|(?:/Users/|/home/|~/|[A-Z]:\\)',clause,re.I):return True
    return False
