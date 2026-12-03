#if ORIGINAL_KK
using System;
using System.Collections;
using System.Linq;
using UnityEngine;

public sealed partial class KksBindingProbe
{
    IEnumerator Run(){
        runtime.enabled=false;Wear(Five);yield return WaitFrames(18);
        var root=cha.objClothes[1];
        target=root.GetComponentsInChildren<SkinnedMeshRenderer>(true).Single(x=>x.name=="SBCST_Target");
        var ctrl=root.GetComponentsInChildren<SkinnedMeshRenderer>(true).Single(x=>x.name=="SBCST_Control5");
        var fifth=ctrl.bones.Single();var stock=target.sharedMesh;var sibling=ctrl.sharedMesh;
        mark=Array.FindIndex(stock.uv2,v=>Mathf.RoundToInt(v.x*256)-1==2);
        Check(mark>=0,"marked S vertex found");
        var source=Instantiate(stock);source.name=stock.name;var delta=new Vector3[source.vertexCount];var zero=new Vector3[delta.Length];
        delta[mark]=Vector3.up*.012f;
        source.AddBlendShapeFrame("KK_test_widen",100,delta,zero,zero);
        target.sharedMesh=source;int shape=source.GetBlendShapeIndex("KK_test_widen");target.SetBlendShapeWeight(shape,73);
        runtime.enabled=true;yield return WaitFrames(30);
        var before=target.sharedMesh;var helper=target.bones.Last();bake=new Mesh();
        Check(before!=source&&helper.name=="SBCST_RenderSpace"&&target.GetBlendShapeWeight(shape)==73,"hybrid with live 73 percent morph");
        var start=fifth.localPosition;var rotation=fifth.localRotation;
        fifth.localRotation=Quaternion.AngleAxis(17,Vector3.up)*rotation;
        fifth.localPosition+=fifth.parent.InverseTransformVector(Vector3.right*.1f);
        yield return WaitFrames(6);
        var posed=WorldPoint();
        var api=AppDomain.CurrentDomain.GetAssemblies().Select(a=>a.GetType("MaterialEditorAPI.MaterialAPI")).First(t=>t!=null);
        var change=api.GetMethod("SetRendererRecalculateNormals",new[]{typeof(GameObject),typeof(string),typeof(bool)});
        Check((bool)change.Invoke(null,new object[]{root,target.name,true}),"real KK Material Editor recalculated normals");
        var external=target.sharedMesh;var expected=external.normals;float meValue=target.GetBlendShapeWeight(shape);
        Check(external!=before&&meValue==73,"ME made a distinct posed copy; live value kept");
        yield return WaitFrames(25);
        var resumed=target.sharedMesh;
        Check(resumed!=source&&resumed!=external&&target.bones.Last().name=="SBCST_RenderSpace"&&external,"new hybrid on private rest mesh; external copy survived");
        Check(Vector3.Distance(posed,WorldPoint())<.0001f,"posed world point preserved, no double deformation");
        Check(resumed.normals.ZipDistance(expected)<.0002f,"all recalculated normals preserved at the submitted pose");
        Check(target.GetBlendShapeWeight(shape)==meValue&&ctrl.sharedMesh==sibling,"live shape and undeclared sibling retained");
        fifth.localPosition+=fifth.parent.InverseTransformVector(Vector3.right*.1f);
        yield return WaitFrames(6);
        float mm=Vector3.Distance(posed,WorldPoint())*1000;
        Check(Mathf.Abs(mm-10)<.15f&&target.sharedMesh==resumed,"fifth bone still drives marked vertex: "+mm+" mm per 100 mm");
        var at73=WorldPoint();target.SetBlendShapeWeight(shape,0);yield return WaitFrames(4);
        Check(Vector3.Distance(at73,WorldPoint())>.0002f,"original exception morph still deforms the rendered point");
        target.SetBlendShapeWeight(shape,73);yield return WaitFrames(4);
        runtime.enabled=false;
        var fallback=target.sharedMesh;
        Check(fallback!=source&&fallback!=external&&fallback.bindposes.Length==stock.bindposes.Length&&target.bones.Length==fallback.bindposes.Length,"disable retained private ME rest mesh without helper");
        var dp=new Vector3[delta.Length];fallback.GetBlendShapeFrameVertices(shape,0,dp,null,null);
        Check(dp[mark].Equals(delta[mark])&&target.GetBlendShapeWeight(shape)==73,"disable restored authored morph delta and live weight");
        runtime.enabled=true;yield return WaitFrames(25);
        Check(target.bones.Last().name=="SBCST_RenderSpace"&&Vector3.Distance(at73,WorldPoint())<.0001f,"ME-edited rest source can be enabled again without drift");
        var bound=target.sharedMesh;string boneName=fifth.name;fifth.name+="_retired";
        var next=Replacement(fifth,boneName);yield return WaitFrames(30);
        var fixedPoint=WorldPoint();fifth.localPosition+=Vector3.right*.1f;yield return WaitFrames(5);
        Check(target.sharedMesh==bound&&Vector3.Distance(fixedPoint,WorldPoint())<.0001f,"same KK hybrid stopped using retired tail");
        next.localPosition+=next.parent.InverseTransformVector(Vector3.right*.1f);yield return WaitFrames(5);
        Check(target.sharedMesh==bound&&Mathf.Abs(Vector3.Distance(fixedPoint,WorldPoint())-.01f)<.00015f,"replacement Transform drives existing KK hybrid");
        next.name+="_late";yield return WaitFrames(210);
        Check(target.sharedMesh==fallback,"missing KK tail fell back to edited rest mesh beyond retry budget");
        next.name=boneName;yield return WaitFrames(80);
        Check(target.sharedMesh!=fallback&&target.bones.Last().name=="SBCST_RenderSpace","late KK tail restored hybrid without re-equipping");
        var fresh=target.sharedMesh;var foreign=Instantiate(fresh);var verts=foreign.vertices;verts[mark].y+=.01f;foreign.vertices=verts;
        var keep=target.bones.Last();target.sharedMesh=foreign;yield return WaitFrames(25);
        Check(target.sharedMesh==foreign && keep && target.bones.Last()==keep,"unknown posed layout left untouched, referenced identity helper still alive");
        fifth.localPosition=start;fifth.localRotation=rotation;
    }
}
internal static class NormalDistances
{
    internal static float ZipDistance(this Vector3[] a,Vector3[] b){
        if(a.Length!=b.Length)return float.PositiveInfinity;float max=0;
        for(int i=0;i<a.Length;i++)max=Mathf.Max(max,(a[i]-b[i]).magnitude);
        return max;
    }
}
#endif
