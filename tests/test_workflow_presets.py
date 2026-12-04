import unittest,importlib,types,sys
from pathlib import Path
pkg=types.ModuleType('preset_test_package');pkg.__path__=[str(Path(__file__).resolve().parents[1]/'kk_vrc_cloth_tools')];sys.modules[pkg.__name__]=pkg
p=importlib.import_module(pkg.__name__+'.workflow_presets')

class PresetTests(unittest.TestCase):
    def test_unweighted_first_segment(self):
        parents={'Body':None,'Root':'Body','Second':'Root','Tip':'Second'}
        result=p.discover_roots(parents,{'Body':'BODY','Second':'DYNAMIC','Tip':'DYNAMIC'},{'Second','Tip'})
        self.assertEqual(result,{'Root':['Second','Tip']})
    def test_body_boundary_and_sibling_chains(self):
        parents={'Body':None,'A':'Body','A1':'A','B':'Body','B1':'B','Support':'Body'}
        r=p.discover_roots(parents,{'Body':'BODY','A1':'REVIEW','B1':'DYNAMIC'},{'A1','B1','Support'},['Support'])
        self.assertEqual(set(r),{'A','B'})
    def test_templates_have_semantic_slots_and_no_dynamic_motion(self):
        self.assertEqual(len(p.motion_templates('WRIST')),6)
        self.assertTrue(all(row[-1] for row in p.motion_templates('WRIST')))
        self.assertFalse(any(row[-1] for row in p.motion_templates('FULL')))
        self.assertEqual(len(p.motion_templates('FULL')),15)
    def test_hinge_flexion_sign_follows_anatomy_not_side(self):
        front,back,up,left=(0,-1,0),(0,1,0),(0,0,1),(1,0,0)
        # T-pose elbows (character faces -Y): flexion brings each hand forward.
        self.assertEqual(p.flexion_sign(up,(.3,0,1.4),(.6,0,1.4),front),-1)
        self.assertEqual(p.flexion_sign(up,(-.3,0,1.4),(-.6,0,1.4),front),1)
        # Knee: flexion moves the foot backwards.
        self.assertEqual(p.flexion_sign(left,(.1,0,.5),(.1,0,.1),back),1)
        with self.assertRaises(ValueError):p.flexion_sign(up,(0,0,1),(0,0,0),front)
        self.assertEqual({v[0] for v in p.HINGE_FLEXION.values()},{'HAND_L','HAND_R','FOOT_L','FOOT_R'})
    def test_unweighted_organizational_root(self):
        parents={'Body':None,'Container':'Body','A':'Container','A1':'A','B':'Container','B1':'B'}
        roles={'Body':'BODY','A1':'REVIEW','B1':'REVIEW'}
        self.assertEqual(p.discover_roots(parents,roles,{'A1','B1'}),{'A':['A1'],'B':['B1']})
        roles['Container']='DYNAMIC'
        self.assertEqual(p.discover_roots(parents,roles,{'A1','B1'}),{'Container':['A1','B1']})

if __name__=='__main__':unittest.main()
