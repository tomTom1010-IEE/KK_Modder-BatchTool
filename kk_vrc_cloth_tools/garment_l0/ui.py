"""G2 panel and operators: L0 garment fitting inside the add-on (export -> fit in the background -> write back).

Flow (G2 plan, user decisions 01/12/2026):
  1. Environment: a separate locked Python environment (environment.py), installed on request.
  1b. Shinano reference (G2.1): generated once from the user's own Shinano 1.02 body (shinano_reference.py); the
     add-on ships no Shinano data. Cached in the user data folder.
  2. Garment: the Shinano rig of a garment imported into the scene and its mesh parts, each with a role:
     Fit (cleaned by L0), Prealign only (shoes, head accessories, wings), Skip (bags, hand-held items, bodies).
  3. KK: the KK armature and KK body; the body must match the reference KK body, else nothing runs or is written.
  4. Fit: export to //garment_fit/<run>/export, then `cli.py fit` in the background (progress, Cancel ends the whole
     process tree including the Blender geometry worker).
  5. Write back: fitted copies (same topology) bound to the KK armature; per-part diagnostics.
"""
import atexit
import json
import queue
import re
import threading
import time
from pathlib import Path

import bpy

from . import DEFAULT_PRESET, diagnostics, environment, process

# ---------------------------------------------------------------- environment (non-blocking)

_env_events = queue.Queue()
_env_thread = None
_env_installer = None
_env = None
_env_status = 'Garment-fit environment not checked yet.'


def env_busy():
    return _env_thread is not None and _env_thread.is_alive()


def _redraw():
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            area.tag_redraw()


def env_poll():
    global _env_status, _env
    while not _env_events.empty():
        kind, value = _env_events.get()
        if kind == 'ready':
            _env = value
            _env_status = 'Garment-fit environment ready (locked versions).'
        else:
            _env_status = value
    _redraw()
    return .5 if env_busy() or not _env_events.empty() else None


def env_start(action):
    global _env_thread, _env_installer, _env_status, _env
    if env_busy():
        return
    events = _env_events
    if action == 'INSTALL':
        _env_installer = environment.Installer(notify=lambda message: events.put(('status', message)))
        _env_status = 'Preparing the garment-fit environment installation...'
    else:
        _env_installer = None
        _env = None
        _env_status = 'Checking the garment-fit environment...'
    installer = _env_installer

    def work():
        try:
            events.put(('ready', installer.install() if installer else environment.detect()))
        except Exception as exc:
            events.put(('error', str(exc)))
    _env_thread = threading.Thread(target=work, daemon=True, name='KKVRC-GarmentFitEnvironment')
    _env_thread.start()
    if not bpy.app.timers.is_registered(env_poll):
        bpy.app.timers.register(env_poll, first_interval=.1)


# ---------------------------------------------------------------- part roles

ROLE_ITEMS = [('CLEAN', 'Fit', 'Cleaned by L0 (default)'),
              ('PREALIGN', 'Prealign only', 'Shoes, accessories, wings, bags, hand-held items: moved with the body '
                                            'correspondence only, not cleaned (the research auxiliary parts)'),
              ('SKIP', 'Skip', 'Not exported, for example the source body bound to the same armature')]
# Defaults follow the research catalogs (docs 24/28): footwear, head and hand accessories, jewellery, wings, tails,
# bags and hand-held items were auxiliary (prealigned only); only bodies are left out. The user reviews every role.
PREALIGN_PREFIXES = ('shoe', 'boot', 'heel', 'sandal', 'sneaker', 'halo', 'crown', 'tiara', 'wing', 'horn', 'tail',
                     'glass', 'goggle', 'lens', 'headset', 'headphone', 'hair', 'earring', 'ring', 'necklace', 'bag',
                     'pouch', 'weapon', 'sword', 'staff', 'syringe', 'bottle', 'phone', 'bouquet', 'veil')
PREALIGN_TOKENS = ('hat', 'cap')
SKIP_TOKENS = ('body',)


def default_role(name):
    tokens = [t for t in re.split(r'[^a-z]+', re.sub(r'([a-z])([A-Z])', r'\1 \2', name).lower()) if t]
    if any(t in SKIP_TOKENS for t in tokens):
        return 'SKIP'
    if any(t in PREALIGN_TOKENS or t.startswith(PREALIGN_PREFIXES) for t in tokens):
        return 'PREALIGN'
    return 'CLEAN'


def garment_meshes(rig):
    found = []
    for obj in bpy.context.scene.objects:
        if obj.type != 'MESH':
            continue
        bound = any(m.type == 'ARMATURE' and m.object == rig for m in obj.modifiers)
        parent, child = obj.parent, False
        while parent is not None:
            if parent == rig:
                child = True
                break
            parent = parent.parent
        if bound or child:
            found.append(obj)
    return sorted(found, key=lambda o: o.name)


class KKVRC_GarmentFitPart(bpy.types.PropertyGroup):
    object: bpy.props.PointerProperty(type=bpy.types.Object)
    role: bpy.props.EnumProperty(items=ROLE_ITEMS, default='CLEAN')


def _armature(self, obj):
    return obj.type == 'ARMATURE'


def _mesh(self, obj):
    return obj.type == 'MESH'


class KKVRC_GarmentFitSettings(bpy.types.PropertyGroup):
    shinano_body: bpy.props.PointerProperty(name='Shinano body', type=bpy.types.Object, poll=_mesh,
                                            description='Body_base of your own Shinano 1.02 import, used once to '
                                                        'generate the Shinano reference')
    garment_rig: bpy.props.PointerProperty(name='Garment armature', type=bpy.types.Object, poll=_armature,
                                           description='The Shinano armature the garment was imported with')
    parts: bpy.props.CollectionProperty(type=KKVRC_GarmentFitPart)
    part_index: bpy.props.IntProperty()
    kk_rig: bpy.props.PointerProperty(name='KK armature', type=bpy.types.Object, poll=_armature)
    kk_body: bpy.props.PointerProperty(name='KK body', type=bpy.types.Object, poll=_mesh,
                                       description='Must match the reference KK body (checked before fitting and writing)')
    preset: bpy.props.EnumProperty(name='Method', default=DEFAULT_PRESET,
                                   items=[('L0+C', 'L0 + foot correction', 'Default: L0 with the flat-foot correction C'),
                                          ('L0', 'L0', 'L0 without the foot correction')])
    run_dir: bpy.props.StringProperty(name='Last run', subtype='DIR_PATH')
    status: bpy.props.StringProperty()
    progress: bpy.props.StringProperty()
    summary: bpy.props.StringProperty()


# ---------------------------------------------------------------- running fits
#
# A fit is a background process (process.FitProcess) held by a plain FitJob and followed by one application timer,
# not by a modal operator. The job has to outlive operators: Cancel, a new run in the same scene, disabling the
# add-on, opening another file and quitting Blender must all reach the process. (G2 E5: with a modal operator, a
# cancelled run's operator lingered until the next window event, took the next run in the same scene for its own,
# unregistered it and left its process running unseen.)

_jobs = {}            # scene pointer -> FitJob; at most one running fit per scene


class FitJob:
    def __init__(self, key, fit, part_count):
        self.key, self.fit, self.part_count = key, fit, part_count


def settings(scene):
    return scene.kkvrc_garment_fit


def safe_name(text):
    return re.sub(r'[^A-Za-z0-9_.-]+', '_', text).strip('_.') or 'garment'


def scene_of(key):
    return next((s for s in bpy.data.scenes if s.as_pointer() == key), None)


def poll_jobs():
    """Application timer: follow every running fit; it ends itself when no fit is left."""
    for job in list(_jobs.values()):
        try:
            follow(job)
        except Exception as exc:          # a fit the panel can no longer follow is stopped, not left running
            _jobs.pop(job.key, None)
            job.fit.stop()
            scene = scene_of(job.key)
            if scene is not None:
                settings(scene).progress = 'Stopped'
                settings(scene).status = f'Fit stopped: the add-on could not follow it ({exc}). See fit.log.'
    _redraw()
    return 1.0 if _jobs else None


def follow(job):
    job.fit.read()
    progress, _, _ = diagnostics.parse(job.fit.lines, job.part_count)
    code = job.fit.poll()
    scene = scene_of(job.key)
    p = settings(scene) if scene is not None else None
    if p is not None:
        p.progress = diagnostics.progress_text(progress)
    if code is None:
        return
    _jobs.pop(job.key, None)
    job.fit.close()
    if p is None:
        return
    run_dir = Path(job.fit.run_dir)
    if code == 0 and (run_dir / 'result' / 'reports' / 'run.json').exists():
        run = json.loads((run_dir / 'result' / 'reports' / 'run.json').read_text(encoding='utf-8'))
        report = diagnostics.summarize(job.fit.lines, run, job.part_count)
        (run_dir / 'diagnostics.json').write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding='utf-8')
        p.summary = json.dumps(report, ensure_ascii=False)
        moving = report['still_moving']
        p.progress = 'Fit complete'
        p.status = (f"Fit complete in {run['timing_s']['total'] / 60:.1f} min. "
                    + (f"{len(moving)} part(s) still moving at the end (see below). " if moving else '')
                    + 'Review, then Write back.')
    elif progress['blocked']:
        p.status = 'Stopped before fitting: ' + progress['blocked']
        p.progress = 'Stopped'
    else:
        tail = [line for line in job.fit.lines if line.strip()][-3:]
        p.status = f'Fit failed (exit code {code}); see fit.log in the run folder. ' + ' | '.join(tail)[-300:]
        p.progress = 'Failed'


def stop_processes():
    """Stop every running fit with its whole process tree. No bpy: also used when Python exits with Blender."""
    for job in list(_jobs.values()):
        try:
            job.fit.stop()
        except Exception:
            pass
    _jobs.clear()


def stop_jobs():
    stop_processes()
    if bpy.app.timers.is_registered(poll_jobs):
        bpy.app.timers.unregister(poll_jobs)


@bpy.app.handlers.persistent
def stop_on_load(*_args):
    """Opening another file frees the scenes the running fits report to: stop them (their run folders stay)."""
    if _jobs:
        print('KK/VRC garment fit: another file is being opened; the running fit is stopped, its run folder stays.')
        stop_jobs()


def shutdown():
    if _env_installer:
        _env_installer.cancel()
    if bpy.app.timers.is_registered(env_poll):
        bpy.app.timers.unregister(env_poll)
    stop_jobs()
    if stop_on_load in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(stop_on_load)
    atexit.unregister(stop_processes)


class KKVRC_OT_garment_fit_environment(bpy.types.Operator):
    bl_idname = 'kkvrc.garment_fit_environment'
    bl_label = 'Garment-fit environment'
    bl_description = 'Check or install the locked Python environment used for garment fitting'
    action: bpy.props.EnumProperty(items=[('DETECT', 'Check', ''), ('INSTALL', 'Install', ''),
                                          ('CANCEL', 'Cancel installation', ''), ('LOG', 'Open installation log', '')])

    def execute(self, context):
        global _env_status
        try:
            if self.action == 'LOG':
                path = environment.runtime_root() / 'install.log'
                if not path.exists():
                    raise ValueError('No installation log yet.')
                bpy.ops.wm.path_open(filepath=str(path))
            elif self.action == 'CANCEL':
                if _env_installer:
                    _env_installer.cancel()
                    _env_status = 'Cancellation requested; waiting for the current step to stop.'
            else:
                if _jobs:
                    raise ValueError('Wait for the running fit to finish before changing the environment.')
                env_start(self.action)
            return {'FINISHED'}
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}


class KKVRC_OT_garment_fit_parts(bpy.types.Operator):
    bl_idname = 'kkvrc.garment_fit_parts'
    bl_label = 'Collect garment parts'
    bl_description = 'List the meshes bound to (or parented under) the garment armature, with default roles'

    def execute(self, context):
        p = settings(context.scene)
        if p.garment_rig is None:
            self.report({'ERROR'}, 'Choose the garment armature first')
            return {'CANCELLED'}
        previous = {it.object.name: it.role for it in p.parts if it.object}
        p.parts.clear()
        for obj in garment_meshes(p.garment_rig):
            item = p.parts.add()
            item.object = obj
            item.role = previous.get(obj.name, default_role(obj.name))
        p.status = f'{len(p.parts)} meshes found; check the roles before fitting.'
        return {'FINISHED'}


class KKVRC_OT_garment_fit_reference(bpy.types.Operator):
    bl_idname = 'kkvrc.garment_fit_reference'
    bl_label = 'Generate Shinano reference'
    bl_description = ('Generate the Shinano side of the reference library from your own Shinano 1.02 body, once per '
                      'computer (the add-on ships no Shinano data)')

    def execute(self, context):
        from . import shinano_reference
        p = settings(context.scene)
        try:
            if _jobs:
                raise ValueError('Wait for the running fit to finish before generating the Shinano reference')
            if context.mode != 'OBJECT':
                raise ValueError('Switch to Object Mode before generating the Shinano reference')
            shinano_reference.generate(p.shinano_body)
            p.status = f"Shinano reference generated from {p.shinano_body.name} ({shinano_reference.VERSION['label']})."
            self.report({'INFO'}, p.status)
            return {'FINISHED'}
        except Exception as exc:
            p.status = str(exc)
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}


class KKVRC_OT_garment_fit_run(bpy.types.Operator):
    bl_idname = 'kkvrc.garment_fit_run'
    bl_label = 'Fit garment to KK'
    bl_description = 'Export the garment, fit it with L0 in the background, then review and write back'

    def execute(self, context):
        from . import blender_export, blender_writeback
        scene = context.scene
        p = settings(scene)
        key = scene.as_pointer()
        try:
            if key in _jobs:
                raise ValueError('A garment fit is already running in this scene')
            if not bpy.data.filepath:
                raise ValueError('Save the .blend file first: each run is kept in //garment_fit/ beside it')
            if p.garment_rig is None:
                raise ValueError('Choose the garment armature')
            from . import shinano_reference
            reference = shinano_reference.cached()
            if reference is None:
                raise ValueError('Generate the Shinano reference first (step 2: choose the body of your own Shinano '
                                 '1.02 import and click Generate)')
            parts = [it.object for it in p.parts if it.object and it.role == 'CLEAN']
            aux = [it.object for it in p.parts if it.object and it.role == 'PREALIGN']
            if not parts:
                raise ValueError('No part has the role Fit; collect the parts and check their roles')
            if p.kk_rig is None:
                raise ValueError('Choose the KK armature')
            body = blender_writeback.check_kk_body(p.kk_body)
            if not body['passed']:
                raise ValueError(body['message'])
            exe, env, _info = _env if _env else environment.detect()
            stamp = time.strftime('%Y%m%d-%H%M%S')
            case = f'{safe_name(p.garment_rig.name)}-{stamp}'
            run_dir = Path(bpy.path.abspath('//garment_fit')) / case
            run_dir.mkdir(parents=True, exist_ok=False)
            p.status = 'Exporting the garment...'
            blender_export.export(p.garment_rig, parts, aux, run_dir / 'export', case_id=case, reference=reference)
            fit = process.FitProcess(exe, env, run_dir, bpy.app.binary_path, p.preset)
            _jobs[key] = FitJob(key, fit, len(parts))
            p.run_dir = str(run_dir)
            p.summary = ''
            p.progress = 'Starting...'
            p.status = 'Fitting in the background; you can keep working. Cancel stops it.'
            if not bpy.app.timers.is_registered(poll_jobs):
                bpy.app.timers.register(poll_jobs, first_interval=1.0, persistent=True)
            return {'FINISHED'}
        except Exception as exc:
            p.status = str(exc)
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}


class KKVRC_OT_garment_fit_cancel(bpy.types.Operator):
    bl_idname = 'kkvrc.garment_fit_cancel'
    bl_label = 'Cancel fit'
    bl_description = 'Stop the running fit and its background Blender worker; nothing is written'

    def execute(self, context):
        job = _jobs.pop(context.scene.as_pointer(), None)
        p = settings(context.scene)
        if job is None:
            p.status = 'No fit is running in this scene.'
            return {'CANCELLED'}
        job.fit.stop()
        p.progress = 'Cancelled'
        p.status = 'Fit cancelled; nothing was written. The partial run stays in its folder.'
        return {'FINISHED'}


class KKVRC_OT_garment_fit_write(bpy.types.Operator):
    bl_idname = 'kkvrc.garment_fit_write'
    bl_label = 'Write back fitted copies'
    bl_description = 'Create fitted copies of the parts on the KK armature; the originals stay unchanged'

    def execute(self, context):
        from . import blender_writeback
        p = settings(context.scene)
        try:
            run_dir = Path(p.run_dir)
            if not (run_dir / 'result' / 'states' / 'L0.npz').exists():
                raise ValueError('No completed fit to write back')
            job = json.loads((run_dir / 'job.json').read_text(encoding='utf-8'))
            names = [it['id'] for it in job['items'] + job.get('auxiliary', [])]
            originals = {n: bpy.data.objects[n] for n in names if n in bpy.data.objects}
            created, report = blender_writeback.write_back(run_dir, originals, p.kk_rig, p.kk_body)
            p.status = f"Wrote {len(created)} fitted copies to collection {report['collection']}."
            return {'FINISHED'}
        except Exception as exc:
            p.status = str(exc)
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}


class KKVRC_OT_garment_fit_open(bpy.types.Operator):
    bl_idname = 'kkvrc.garment_fit_open'
    bl_label = 'Open run folder'

    def execute(self, context):
        p = settings(context.scene)
        if not p.run_dir or not Path(p.run_dir).exists():
            self.report({'ERROR'}, 'No run folder yet')
            return {'CANCELLED'}
        bpy.ops.wm.path_open(filepath=p.run_dir)
        return {'FINISHED'}


class KKVRC_UL_garment_fit_parts(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        row.label(text=item.object.name if item.object else '(missing)', icon='MESH_DATA')
        row.prop(item, 'role', text='')


def draw_summary(layout, p):
    if not p.summary:
        return
    report = json.loads(p.summary)
    box = layout.box()
    box.label(text='Diagnostics')
    foot = report.get('foot') or {}
    if foot.get('applied'):
        box.label(text=f"Foot correction: {foot.get('moved_vertices', 0)} vertices moved "
                       f"({', '.join(foot.get('reaching_parts') or []) or 'no part reaches the forefoot'})")
    lids = report.get('lids') or {}
    if lids.get('items_with_lids'):
        box.label(text='Lid faces removed while solving: ' + ', '.join(lids['items_with_lids']))
    final = report.get('final_audit') or {}
    if final:
        box.label(text=f"Final audit: {final.get('body_crossings', 0)} body crossings, "
                       f"{final.get('new_self_polygon_pairs', 0)} new self intersections, "
                       f"{final.get('new_layer_polygon_pairs', 0)} new layer intersections")
    moving = report.get('still_moving') or []
    if moving:
        col = box.column(align=True)
        col.label(text='Still moving at the end (last regional step >= 1 mm; check these closely):', icon='ERROR')
        for name in moving:
            info = report['parts'].get(name, {})
            col.label(text=f"  {name}: {info.get('regional_last_step_mm', 0):.2f} mm ({info.get('regional_band', '')})")


CATEGORY = 'garment fit'     # its own sidebar tab, apart from the weight tools in 'KK/VRC Tools' (user, 02/12/2026)


class KKVRC_PT_garment_fit(bpy.types.Panel):
    bl_label = 'Garment Fit (L0)'
    bl_idname = 'KKVRC_PT_garment_fit'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = CATEGORY

    def draw(self, context):
        layout = self.layout
        p = settings(context.scene)
        box = layout.box()
        box.label(text='1. Environment')
        box.label(text=_env_status)
        row = box.row(align=True)
        row.enabled = not env_busy()
        row.operator('kkvrc.garment_fit_environment', text='Check').action = 'DETECT'
        row.operator('kkvrc.garment_fit_environment', text='Install garment-fit environment').action = 'INSTALL'
        box.label(text='Installing downloads Python 3.12 and the locked packages (internet required).')
        if env_busy() and _env_installer:
            box.operator('kkvrc.garment_fit_environment', text='Cancel installation').action = 'CANCEL'
        if environment.runtime_root().joinpath('install.log').exists():
            box.operator('kkvrc.garment_fit_environment', text='Open installation log').action = 'LOG'

        from . import shinano_reference
        box = layout.box()
        box.label(text='2. Shinano reference')
        ready = shinano_reference.cached() is not None
        box.label(text=f"Generated ({shinano_reference.VERSION['label']})." if ready else
                  'Not generated yet: import your own Shinano 1.02 once and choose its body.',
                  icon='CHECKMARK' if ready else 'INFO')
        box.prop(p, 'shinano_body')
        box.operator('kkvrc.garment_fit_reference',
                     text='Regenerate Shinano reference' if ready else 'Generate Shinano reference')

        box = layout.box()
        box.label(text='3. Garment (Shinano)')
        box.prop(p, 'garment_rig')
        box.operator('kkvrc.garment_fit_parts', text='Collect parts')
        if p.parts:
            box.template_list('KKVRC_UL_garment_fit_parts', '', p, 'parts', p, 'part_index', rows=4)
        box.label(text='Shape keys keep their scene values (heel keys are set to 0).')

        box = layout.box()
        box.label(text='4. KK target')
        box.prop(p, 'kk_rig')
        box.prop(p, 'kk_body')

        box = layout.box()
        box.label(text='5. Fit')
        box.prop(p, 'preset')
        running = context.scene.as_pointer() in _jobs
        if running:
            box.label(text=p.progress or 'Running...', icon='TIME')
            box.operator('kkvrc.garment_fit_cancel', text='Cancel', icon='CANCEL')
        else:
            box.operator('kkvrc.garment_fit_run', text='Fit garment to KK', icon='PLAY')
        if p.status:
            for line in _wrap(p.status, 70):
                box.label(text=line)

        box = layout.box()
        box.label(text='6. Result')
        row = box.row(align=True)
        row.enabled = bool(p.summary) and not running
        row.operator('kkvrc.garment_fit_write', text='Write back fitted copies', icon='CHECKMARK')
        box.operator('kkvrc.garment_fit_open', text='Open run folder', icon='FILE_FOLDER')
        draw_summary(box, p)


def _wrap(text, width):
    words, lines, line = text.split(), [], ''
    for w in words:
        if len(line) + len(w) + 1 > width and line:
            lines.append(line)
            line = w
        else:
            line = (line + ' ' + w).strip()
    if line:
        lines.append(line)
    return lines


CLASSES = (KKVRC_GarmentFitPart, KKVRC_GarmentFitSettings, KKVRC_OT_garment_fit_environment,
           KKVRC_OT_garment_fit_parts, KKVRC_OT_garment_fit_reference, KKVRC_OT_garment_fit_run, KKVRC_OT_garment_fit_cancel,
           KKVRC_OT_garment_fit_write, KKVRC_OT_garment_fit_open, KKVRC_UL_garment_fit_parts, KKVRC_PT_garment_fit)


def register_properties():
    """Scene settings, plus the hooks that stop running fits when another file is opened or Blender exits."""
    bpy.types.Scene.kkvrc_garment_fit = bpy.props.PointerProperty(type=KKVRC_GarmentFitSettings)
    if stop_on_load not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(stop_on_load)
    atexit.register(stop_processes)


def unregister_properties():
    if hasattr(bpy.types.Scene, 'kkvrc_garment_fit'):
        del bpy.types.Scene.kkvrc_garment_fit
