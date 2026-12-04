"""Progress and per-part diagnostics from a fit log (pure Python: no numpy, no bpy).

Log lines of the frozen cleanup (one per event, part names may contain spaces):
  START <case> <stage> <part> <vertices>        stage = Regional | ContinueProposal
  ITER  <case> <stage> <part> {json}            Regional: max_step in m; ContinueProposal: max_step_mm
  DONE  <case> <stage> <part>
  E3_QP <k> {json}                              joint E3 solves
  AUDIT <label> {json} <seconds>                geometry audits; 'Stored-precision final' is the last one
  L0_STAGE <name> / L0_BLOCKED <reason> / L0_COMPLETE <case> ...   from cli.py fit and the runner
Convergence bands follow doc 32: the last Regional step of a part, < 0.1, 0.1-1, 1-3, 3-12 mm and the 12 mm cap;
a part whose last Regional step is >= 1 mm is reported as still moving (its result carries solver noise of
millimetres to centimetres on another machine or thread count).
"""
import json

STILL_MOVING_MM = 1.0
BANDS = ((0.1, '< 0.1 mm'), (1.0, '0.1-1 mm'), (3.0, '1-3 mm'), (11.999, '3-12 mm'), (float('inf'), '12 mm cap'))
STAGE_NAMES = {'Regional': 'Regional fit', 'ContinueProposal': 'Continuation'}


def band(mm):
    return next(label for limit, label in BANDS if mm < limit)


def _json_tail(text):
    start = text.find('{')
    if start < 0:
        return None, text
    head, body = text[:start].strip(), text[start:]
    decoder = json.JSONDecoder()
    try:
        value, _ = decoder.raw_decode(body)
    except ValueError:
        return None, head
    return value, head


def parse(lines, part_count=None):
    """Return (progress, per-part diagnostics, audits) from log lines; part_count = parts in the job."""
    state = {'stage': 'Preparing', 'done': {'Regional': set(), 'ContinueProposal': set()}, 'e3': 0,
             'blocked': None, 'complete': False}
    per_part, audits = {}, {}
    for raw in lines:
        line = raw.rstrip('\n')
        word = line.split(' ', 1)[0]
        rest = line[len(word) + 1:]
        if word == 'L0_STAGE':
            state['stage'] = rest.strip() or state['stage']
        elif word == 'L0_BLOCKED':
            state['blocked'] = rest.strip()
        elif word == 'L0_COMPLETE':
            state['complete'] = True
        elif word in ('START', 'DONE', 'ITER'):
            bits = rest.split(' ', 2)
            if len(bits) < 3:
                continue
            _case, stage, tail = bits
            if stage not in state['done']:
                continue
            if word == 'START':
                name, _, count = tail.rpartition(' ')
                state['stage'] = STAGE_NAMES[stage]
                per_part.setdefault(name, {})['vertices'] = int(count) if count.isdigit() else None
            elif word == 'DONE':
                state['done'][stage].add(tail.strip())
            else:
                value, name = _json_tail(tail)
                if value is None:
                    continue
                info = per_part.setdefault(name, {})
                if stage == 'Regional':
                    info['regional_iterations'] = info.get('regional_iterations', 0) + 1
                    info['regional_last_step_mm'] = 1000.0 * float(value.get('max_step', 0.0))
                    info['regional_last_stage'] = value.get('stage')
                else:
                    info['continuation_iterations'] = int(value.get('iteration', 0))
                    info['continuation_last_step_mm'] = float(value.get('max_step_mm', 0.0))
        elif word == 'E3_QP':
            state['e3'] += 1
            state['stage'] = 'Joint E3'
        elif word == 'AUDIT':
            value, label = _json_tail(rest)
            if value is not None:
                audits[label] = value
    for name, info in per_part.items():
        step = info.get('regional_last_step_mm')
        if step is not None:
            info['regional_band'] = band(step)
            info['still_moving'] = step >= STILL_MOVING_MM
    total = part_count if part_count else len(per_part)
    progress = {'stage': state['stage'], 'parts': total,
                'regional_done': len(state['done']['Regional']),
                'continuation_done': len(state['done']['ContinueProposal']),
                'e3_solves': state['e3'], 'blocked': state['blocked'], 'complete': state['complete']}
    return progress, per_part, audits


def progress_text(progress):
    if progress['blocked']:
        return 'Stopped: ' + progress['blocked']
    if progress['complete']:
        return 'Fit complete'
    stage = progress['stage']
    if stage == 'Regional fit':
        return f"Regional fit {progress['regional_done']}/{progress['parts']} parts"
    if stage == 'Continuation':
        return f"Continuation {progress['continuation_done']}/{progress['parts']} parts"
    if stage == 'Joint E3':
        return f"Joint E3 (solve {progress['e3_solves']})"
    return stage


def summarize(log_lines, run_report=None, part_count=None):
    """Diagnostics for the panel and diagnostics.json."""
    progress, per_part, audits = parse(log_lines, part_count)
    final = audits.get('Stored-precision final')
    report = {'progress': progress, 'parts': per_part, 'final_audit': final,
              'still_moving': sorted(n for n, i in per_part.items() if i.get('still_moving')),
              'bands': {label: sorted(n for n, i in per_part.items() if i.get('regional_band') == label)
                        for _, label in BANDS}}
    if run_report:
        report['foot'] = run_report.get('foot')
        report['lids'] = run_report.get('lids')
        report['base'] = run_report.get('base')
        report['timing_s'] = run_report.get('timing_s')
    return report
