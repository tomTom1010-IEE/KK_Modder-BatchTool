using System;
using System.Collections;
using System.IO;
using System.Linq;
using System.Reflection;
using BepInEx;
using BepInEx.Bootstrap;
using Studio;
using UnityEngine;

// Runs only in a disposable, empty-start StudioMCP session with one explicitly selected actor.
[BepInPlugin("sbcst.tests.bindingregistry","SX binding regression probe","0.1")]
[BepInProcess("CharaStudio.exe")]
public sealed partial class KksBindingProbe:BaseUnityPlugin
{
    const string Five="chara/sbcst/five_bones.unity3d", His="chara/sbcst/his503.unity3d";
    string outDir,session;int actor;float started;bool requested,done;
    ChaControl cha;Behaviour runtime; SkinnedMeshRenderer target; Mesh bake; int mark;
    void Awake(){
        var args=Environment.GetCommandLineArgs();
#if ORIGINAL_KK
        int i=Array.IndexOf(args,"-sbcstKKMaterialTestOut");
#else
        int i=Array.IndexOf(args,"-sbcstStudioProbeOut");
#endif
        if(i<0 || Environment.GetEnvironmentVariable("STUDIOMCP_ALLOW_WRITES")!="1"){enabled=false;return;}
        outDir=args[i+1];Application.runInBackground=true;
        File.WriteAllText(Path.Combine(outDir,"frames.tsv"),"frame\tcheck\n");
    }
    void Check(bool ok,string label){
        if(!ok)throw new Exception(label);
        File.AppendAllText(Path.Combine(outDir,"frames.tsv"),Time.frameCount+"\t"+label+"\n");
    }
    void End(string msg){done=true;var p=Path.Combine(outDir,"pulse.result");File.WriteAllText(p+".tmp",msg);File.Move(p+".tmp",p);}
    void Update(){
        if(done||!enabled||outDir==null)return;
        try{
            if(!requested){var p=Path.Combine(outDir,"pulse.request");if(!File.Exists(p))return;
                var lines=File.ReadAllLines(p);session=lines[0];actor=int.Parse(lines[1]);requested=true;started=Time.realtimeSinceStartup;}
            if(Time.realtimeSinceStartup-started>90)throw new TimeoutException("lifecycle checks timed out");
            if(cha)return;
            var st=Studio.Studio.Instance;
            if(st.dicObjectCtrl.Count!=1 || !(st.dicObjectCtrl[actor] is OCICharFemale))throw new Exception("Actor mismatch");
            var bridge=Chainloader.PluginInfos["com.tomtom.studiomcp"].Instance;
            if((string)bridge.GetType().GetField("Session",BindingFlags.NonPublic|BindingFlags.Instance).GetValue(bridge)!=session)throw new Exception("Session mismatch");
            var c=((OCIChar)st.dicObjectCtrl[actor]).charInfo;
            if(!c||!c.loadEnd||!c.hiPoly||Time.realtimeSinceStartup-started<3)return;
            cha=c;runtime=Chainloader.PluginInfos["sbcst.garment.extendedskinning"].Instance;
            StartCoroutine(Guarded());
        }catch(Exception e){End(e.ToString());}
    }
    IEnumerator Guarded(){
        var it=Run();
        for(;;){
            object next=null;bool more;
            try{more=it.MoveNext();if(more)next=it.Current;}
            catch(Exception e){End(e.ToString());yield break;}
            if(!more){End("OK");yield break;}
            yield return next;
        }
    }
    void Wear(string bundle){
        var top=cha.infoClothes[0];if(top!=null && top.GetInfo(ChaListDefine.KeyType.Coordinate)=="2"){
            var alt=cha.lstCtrl.GetCategoryInfo(ChaListDefine.CategoryNo.co_top).Where(v=>v.Key<100000&&v.Value.GetInfo(ChaListDefine.KeyType.Coordinate)!="2"&&v.Value.GetInfo(ChaListDefine.KeyType.MainData)!="p_dummy").OrderBy(v=>v.Key).First();
            cha.ChangeClothesTop(alt.Key,0,0,0,true);}
        int id=cha.lstCtrl.GetCategoryInfo(ChaListDefine.CategoryNo.co_bot).Single(k=>k.Value.GetInfo(ChaListDefine.KeyType.MainAB)==bundle).Key;
#if ORIGINAL_KK
        var loading=cha.ChangeClothesBotAsync(id,true,false);
        while(loading.MoveNext())if(loading.Current!=null)throw new Exception("Expected synchronous clothing path");
#else
        cha.ChangeClothesBotNoAsync(id,true,true);
#endif
        cha.SetClothesState(1,0);
        Check(cha.infoClothes[1].Id==id && cha.objClothes[1],"equipped "+bundle);
    }
    IEnumerator WaitFrames(int count){while(count-->0)yield return null;}
    Vector3 WorldPoint(){target.BakeMesh(bake);return target.transform.TransformPoint(bake.vertices[mark]);}
    Transform Replacement(Transform old,string name){
        var t=new GameObject(name).transform;t.SetParent(old.parent,false);t.localPosition=old.localPosition;
        t.localRotation=old.localRotation;t.localScale=old.localScale;return t;
    }
#if !ORIGINAL_KK
    bool Rolled(Mesh stock){return target.sharedMesh && target.sharedMesh!=stock && target.sharedMesh.GetBonesPerVertex()[mark]>4;}
    static int LongRows(Mesh mesh){
        var counts=mesh.GetBonesPerVertex();int n=0;
        for(int i=0;i<counts.Length;i++)if(counts[i]>4)n++;
        return n;
    }
    IEnumerator Run(){
        runtime.enabled=false;QualitySettings.skinWeights=SkinWeights.FourBones;
        Wear(Five);yield return WaitFrames(16);
        var root=cha.objClothes[1];target=root.GetComponentsInChildren<SkinnedMeshRenderer>(true).Single(x=>x.name=="SBCST_Target");
        var ctrl=root.GetComponentsInChildren<SkinnedMeshRenderer>(true).Single(x=>x.name=="SBCST_Control5");
        var fifth=ctrl.bones.Single();var name=fifth.name;var stock=target.sharedMesh;var ctrlMesh=ctrl.sharedMesh;
        var u=stock.uv2;mark=Array.FindIndex(u,v=>Mathf.RoundToInt(v.x*256)-1==2);
        Check(mark>=0&&stock.GetBonesPerVertex()[mark]==4,"packaged four-weight source");
        bake=new Mesh();
        fifth.name=name+"_loading";target.SetBlendShapeWeight(0,37);runtime.enabled=true;
        yield return WaitFrames(210);
        Check(target.sharedMesh==stock,"missing tail stayed on S beyond retry budget");
        fifth.name=name;yield return WaitFrames(80);
        Check(Rolled(stock)&&target.bones.Contains(fifth)&&target.GetBlendShapeWeight(0)==37,"late bone woke dormant target on same S");
        var installed=target.sharedMesh;var bones=target.bones;var pos=fifth.localPosition;
        for(int i=0;i<40;i++){fifth.localPosition=pos+new Vector3(i*.0005f,0,0);yield return null;}
        fifth.localPosition=pos;
        Check(target.sharedMesh==installed&&target.bones.SequenceEqual(bones),"pose changes did not reinstall mesh or change bone instances");

        fifth.name=name+"_old";var tail=Replacement(fifth,name);
        yield return WaitFrames(30);
        Check(target.sharedMesh==installed&&target.bones.Contains(tail)&&!target.bones.Contains(fifth),"same mesh remapped live tail to replacement Transform");
        var fixedPoint=WorldPoint();fifth.localPosition+=Vector3.right*.1f;
        Check(Vector3.Distance(fixedPoint,WorldPoint())<.00001f,"old bone no longer drives mesh");
        tail.localPosition+=tail.parent.InverseTransformVector(Vector3.right*.1f);
        Check(Mathf.Abs(Vector3.Distance(fixedPoint,WorldPoint())-.01f)<.0001f,"new 10cm tail moves 10 percent vertex by 1cm");
        tail.localPosition=pos;fifth.localPosition=pos;

        var first=target.bones[0];string firstName=first.name;first.name=firstName+"_old";
        yield return WaitFrames(38);Check(target.sharedMesh==stock,"missing original-palette bone falls back to S");
        var firstNew=Replacement(first,firstName);yield return WaitFrames(85);
        Check(Rolled(stock)&&target.bones[0]==firstNew,"source slot repaired without re-equipping");
        runtime.enabled=false;yield return WaitFrames(2);
        Check(target.sharedMesh==stock&&target.bones[0]==firstNew&&target.bones.Length==stock.bindposes.Length,"disable restores S without restoring dead/obsolete bone reference");
        runtime.enabled=true;yield return WaitFrames(25);

        var oldRig=tail.parent;var host=oldRig.parent;var mount=new GameObject("LiveInWearerMount").transform;mount.SetParent(host,false);
        var beforeMove=target.sharedMesh;oldRig.SetParent(mount,true);yield return WaitFrames(30);
        Check(target.sharedMesh==beforeMove && target.bones.Contains(tail),"same live rig reparented inside wearer keeps SX");
        oldRig.SetParent(host,true);yield return WaitFrames(25);Destroy(mount.gameObject);
        oldRig.SetParent(null,true);yield return WaitFrames(35);
        Check(target.sharedMesh==beforeMove&&target.bones.Contains(tail),"explicitly referenced live rig held in world space stays active");
        tail.name=name+"_absent";
        yield return WaitFrames(210);
        Check(target.sharedMesh==stock,"missing tail on detached rig pauses beyond retry budget");
        tail.name=name;
        var nextRig=new GameObject(oldRig.name).transform;nextRig.SetParent(host,false);
        nextRig.position=oldRig.position;nextRig.rotation=oldRig.rotation;
        for(int j=0;j<oldRig.childCount;j++){
            var bone=oldRig.GetChild(j);var replacement=new GameObject(bone.name).transform;
            replacement.SetParent(nextRig,false);replacement.localPosition=bone.localPosition;
            replacement.localRotation=bone.localRotation;replacement.localScale=bone.localScale;
        }
        yield return WaitFrames(85);
        Check(Rolled(stock)&&target.bones.All(x=>x.parent==nextRig),"replacement skeleton acquired after old anchor detached, on unchanged garment");
        var decoy=new GameObject(nextRig.name).transform;decoy.SetParent(host,false);decoy.SetSiblingIndex(0);
        var stable=target.sharedMesh;yield return WaitFrames(28);
        Check(target.sharedMesh==stable&&target.bones.All(x=>x.parent==nextRig),"same-named neighbouring rig cannot steal the renderer's live bindings");
        Destroy(decoy.gameObject);

        var api=AppDomain.CurrentDomain.GetAssemblies().Select(a=>a.GetType("MaterialEditorAPI.MaterialAPI")).First(t=>t!=null);
        var norm=api.GetMethod("SetRendererRecalculateNormals",new[]{typeof(GameObject),typeof(string),typeof(bool)});
        target.SetBlendShapeWeight(0,74);
        var pre=target.sharedMesh;norm.Invoke(null,new object[]{root,target.name,true});var foreign=target.sharedMesh;
        var normals=foreign.normals;var shapes=foreign.blendShapeCount;
        yield return WaitFrames(40);
        Check(foreign!=pre&&target.sharedMesh==foreign&&QualitySettings.skinWeights==SkinWeights.Unlimited,"ME mesh adopted by identity, no third clone");
        Check(target.sharedMesh.normals.SequenceEqual(normals)&&target.sharedMesh.blendShapeCount==shapes&&target.GetBlendShapeWeight(0)==74,"ME normals, morph and live value preserved");
        Check(ctrl.sharedMesh==ctrlMesh,"undeclared sibling renderer untouched");

        var bad=Instantiate(foreign);var v=bad.vertices;v[0].x+=.002f;bad.vertices=v;target.sharedMesh=bad;
        yield return WaitFrames(25);Check(target.sharedMesh==bad&&QualitySettings.skinWeights==SkinWeights.FourBones,"same-name geometry mismatch rejected; external mesh survives");
        var badPose=Instantiate(foreign);var bp=badPose.bindposes;bp[0].m03+=.2f;badPose.bindposes=bp;target.sharedMesh=badPose;
        yield return WaitFrames(25);Check(target.sharedMesh==badPose&&QualitySettings.skinWeights==SkinWeights.FourBones,"incompatible bindpose rejected");
        target.sharedMesh=foreign;yield return WaitFrames(25);
        Check(target.sharedMesh==foreign&&QualitySettings.skinWeights==SkinWeights.Unlimited,"valid replacement adopted again");
        runtime.enabled=false;
        Check(foreign&&target.sharedMesh==foreign&&target.GetBlendShapeWeight(0)==74,"disable does not destroy/edit borrowed mesh");
        Destroy(bad);Destroy(badPose);
        oldRig.SetParent(host,true);
        target.bones=target.bones.Select(x=>oldRig.Find(x.name)).ToArray();
        Destroy(nextRig.gameObject);yield return WaitFrames(2);

        Wear(His);yield return WaitFrames(20);
        var desc=Sbcst.Skinning.WeightAttachment.Read(CommonLib.LoadAsset<TextAsset>(His,"sbcst_his503_sx",false).bytes);
        var skirt=cha.objClothes[1].transform.Find(desc.RendererPath).GetComponent<SkinnedMeshRenderer>();
        var s=skirt.sharedMesh;Check(LongRows(s)==0,"non-probe garment starts in S");
        runtime.enabled=true;yield return WaitFrames(50);
        int e=LongRows(skirt.sharedMesh);
        Check(skirt.sharedMesh!=s&&e>5000&&QualitySettings.skinWeights==SkinWeights.Unlimited,"unmodified His503 zipmod auto-discovered; native extended rows="+e);
        runtime.enabled=false;Check(skirt.sharedMesh==s&&LongRows(s)==0,"His503 disable restored original garment");
        var gloves=cha.lstCtrl.GetCategoryInfo(ChaListDefine.CategoryNo.co_gloves);
        foreach(var entry in new[]{"SX declared glove control","SX wrong owner control"}){
            int id=gloves.Single(v=>v.Value.Name==entry).Key;
            cha.ChangeClothesGlovesNoAsync(id,true);
            yield return WaitFrames(18);
            var glove=cha.objClothes[4].GetComponentsInChildren<SkinnedMeshRenderer>(true).Single(x=>x.name=="SBCST_Target");
            var plain=glove.sharedMesh;
            runtime.enabled=true;yield return WaitFrames(36);
            bool owner=entry=="SX declared glove control";
            Check(cha.infoClothes[4].Id==id && (glove.sharedMesh!=plain)==owner && (LongRows(glove.sharedMesh)>0)==owner,
                "non-bottom slot verified: "+entry);
            runtime.enabled=false;
        }
    }
#endif
}
