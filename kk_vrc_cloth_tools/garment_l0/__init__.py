"""L0 static garment fitting (solidified from the garment-fitting research line, G1).

The numerical modules are the frozen research modules of kk_vrc_cloth_tools (cage_*, garment_*), unchanged.
This subpackage adds the runner that reproduces the L0 cleanup of research docs 26/28/31:
F1a prealignment, optional foot correction C (Shinano -> KK, flat feet), lid rule revision 2 with solving
copies and reattachment, and the frozen cleanup (Regional, ContinueProposal, joint E3) with the round overrides.

Run it outside Blender, in the locked garment-fit environment: garment_l0/cli.py (see its docstring).
G2 adds the end-to-end tool inside the add-on (panel 'Garment Fit (L0)' in its own sidebar tab 'garment fit',
apart from the weight tools in 'KK/VRC Tools'): export from
the scene (blender_export), job and input gate (prepare, `cli.py fit`), background run (process), per-part
diagnostics (diagnostics) and write-back of fitted copies on the KK rig (blender_writeback).
Importing this package does not import numpy or bpy.
"""
VERSION = 'g2'
PRESETS = ('L0', 'L0+C')
DEFAULT_PRESET = 'L0+C'
