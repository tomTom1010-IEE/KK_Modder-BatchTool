using System;
using System.Collections.Generic;
using UnityEngine;
using Object = UnityEngine.Object;

namespace Sbcst.Skinning
{
    // 5.6 keeps skinning ordinary vertices. The helper's identity palette
    // matrix lets us submit final renderer-local attributes for exceptions.
    public sealed class KkHybridSkin : IDisposable
    {
        readonly SkinnedMeshRenderer renderer;
        readonly Mesh original;
        readonly Transform[] originalBones;
        readonly SkinQuality originalQuality;
        readonly Bounds originalBounds;
        readonly WeightAttachment attachment;
        readonly Transform[] palette;
        readonly Transform helper;
        readonly Matrix4x4[] skin;
        readonly Vector3[] positions, normals, restPosition, restNormal;
        readonly Vector4[] tangents, restTangent;
        readonly Vector3[] shapePosition, shapeNormal, shapeTangent;
        readonly Shape[] shapes;
        readonly float[] shapeWeights;
        bool submitted;
        public readonly Mesh Mesh;
        internal readonly AttachmentBinding Binding;

        sealed class Delta
        {
            public float Weight;
            public Vector3[] P, N, T;
        }
        sealed class Shape
        {
            public Delta[] Frames;
        }

        public KkHybridSkin(SkinnedMeshRenderer renderer, WeightAttachment attachment) : this(renderer,attachment,null,null) { }

        internal KkHybridSkin(SkinnedMeshRenderer renderer, WeightAttachment attachment,AttachmentBinding previous,Transform character)
        {
            this.renderer=renderer; this.attachment=attachment;
            original=renderer.sharedMesh; originalBones=renderer.bones;
            originalBounds=renderer.localBounds; originalQuality=renderer.quality;
            var binding=Binding=AttachmentBinding.ForMesh(renderer,attachment,previous,character);
            palette=binding.Palette;
            skin=new Matrix4x4[palette.Length];
            positions=original.vertices; normals=original.normals; tangents=original.tangents;
            int n=attachment.Rows.Length;
            restPosition=new Vector3[n]; restNormal=new Vector3[n]; restTangent=new Vector4[n];
            shapePosition=new Vector3[n]; shapeNormal=new Vector3[n]; shapeTangent=new Vector3[n];
            shapes=new Shape[original.blendShapeCount]; shapeWeights=new float[shapes.Length];
            for (int i=0;i<n;++i)
            {
                int v=attachment.Rows[i].Index;
                restPosition[i]=positions[v];
                if (normals.Length!=0) restNormal[i]=normals[v];
                if (tangents.Length!=0) restTangent[i]=tangents[v];
            }
            var weights=original.boneWeights;
            for (int i=0;i<n;++i)
                weights[attachment.Rows[i].Index]=new BoneWeight {boneIndex0=originalBones.Length,weight0=1};
            var bones=new Transform[originalBones.Length+1];
            var poses=new Matrix4x4[bones.Length];
            Array.Copy(binding.Bones,bones,originalBones.Length); original.bindposes.CopyTo(poses,0);
            poses[bones.Length-1]=Matrix4x4.identity;
            for(int s=0;s<shapes.Length;++s) shapeWeights[s]=renderer.GetBlendShapeWeight(s);
            helper=new GameObject("SBCST_RenderSpace").transform;
            helper.SetParent(renderer.transform,false); bones[bones.Length-1]=helper;
            Mesh=Object.Instantiate(original);
            try
            {
                Mesh.MarkDynamic(); Mesh.bindposes=poses; Mesh.boneWeights=weights;
                BuildShapes();
                renderer.bones=bones; renderer.sharedMesh=Mesh; renderer.quality=SkinQuality.Bone4;
                for(int s=0;s<shapes.Length;++s) renderer.SetBlendShapeWeight(s,shapeWeights[s]);
                Submit();
            }
            catch { Dispose(); throw; }
        }

        void BuildShapes()
        {
            if (shapes.Length==0) return;
            Mesh.ClearBlendShapes();
            int nv=positions.Length, n=restPosition.Length;
            var dp=new Vector3[nv]; var dn=new Vector3[nv]; var dt=new Vector3[nv];
            for(int s=0;s<shapes.Length;++s)
            {
                var frames=new List<Delta>();
                bool hasZero=false;
                for (int f=0;f<original.GetBlendShapeFrameCount(s);++f)
                {
                    original.GetBlendShapeFrameVertices(s,f,dp,dn,dt);
                    float w=original.GetBlendShapeFrameWeight(s,f);
                    var d=new Delta { Weight=w,P=new Vector3[n],N=new Vector3[n],T=new Vector3[n] };
                    for(int i=0;i<n;++i)
                    {
                        int v=attachment.Rows[i].Index;
                        d.P[i]=dp[v]; d.N[i]=dn[v]; d.T[i]=dt[v];
                        dp[v]=Vector3.zero; dn[v]=Vector3.zero; dt[v]=Vector3.zero;
                    }
                    Mesh.AddBlendShapeFrame(original.GetBlendShapeName(s),w,dp,dn,dt);
                    frames.Add(d); hasZero|=w==0;
                }
                if(!hasZero) frames.Add(new Delta { Weight=0 });
                frames.Sort(delegate(Delta a,Delta b){return a.Weight.CompareTo(b.Weight);});
                shapes[s]=new Shape{Frames=frames.ToArray()};
            }
        }

        // Each channel interpolates its frames plus the neutral pose. Preserve
        // native deltas on the ordinary vertices when rebuilding the Mesh.
        void Accumulate(int shape, float weight)
        {
            Delta[] f=shapes[shape].Frames;
            if (f.Length==1) { Add(f[0],1); return; }
            int upper=1;
            while(upper<f.Length-1 && weight>f[upper].Weight) ++upper;
            float t=(weight-f[upper-1].Weight)/(f[upper].Weight-f[upper-1].Weight);
            Add(f[upper-1],1-t); Add(f[upper],t);
        }
        void Add(Delta d,float factor)
        {
            if(d.P==null || factor==0) return;
            for (int i=0;i<shapePosition.Length;++i)
            {
                shapePosition[i]+=d.P[i]*factor; shapeNormal[i]+=d.N[i]*factor; shapeTangent[i]+=d.T[i]*factor;
            }
        }

        internal bool EnsureBones(Transform character)
        {
            var live=renderer.bones; int n=originalBones.Length;
            bool hasHelper=live.Length==n+1 && live[n]==helper;
            if(hasHelper && Binding.Matches(live,n,character)) return false;
            Binding.Remap(live,hasHelper?n:live.Length,character);
            var patched=new Transform[n+1];
            Array.Copy(Binding.Bones,patched,n); patched[n]=helper;
            renderer.bones=patched; submitted=false;
            return true;
        }

        public void Submit()
        {
            if (!renderer || !helper || renderer.sharedMesh!=Mesh) throw new InvalidOperationException("KK garment was rebound");
            var inverse=renderer.transform.worldToLocalMatrix;
            bool changed=!submitted;
            for (int j=0;j<palette.Length;++j)
            {
                if (!palette[j]) throw new BonesPending("KK garment bone was removed");
                var m=inverse*palette[j].localToWorldMatrix*attachment.Bindposes[j];
                for (int k=0;!changed && k<16;++k) if (m[k]!=skin[j][k]) changed=true;
                skin[j]=m;
            }
            for(int s=0;s<shapes.Length;++s)
            {
                float value=renderer.GetBlendShapeWeight(s);
                if(value!=shapeWeights[s]) changed=true;
                shapeWeights[s]=value;
            }
            if (!changed) return;
            for(int i=0;i<restPosition.Length;++i)
            {
                shapePosition[i]=restPosition[i]; shapeNormal[i]=restNormal[i]; shapeTangent[i]=restTangent[i];
            }
            for(int s=0;s<shapes.Length;++s) Accumulate(s,shapeWeights[s]);
            Bounds limits=originalBounds;
            Matrix4x4 toRoot=renderer.rootBone ? renderer.rootBone.worldToLocalMatrix*renderer.transform.localToWorldMatrix : Matrix4x4.identity;
            for(int i=0;i<attachment.Rows.Length;++i)
            {
                var row=attachment.Rows[i];
                Vector3 p=Vector3.zero, n=Vector3.zero, t=Vector3.zero, bt=Vector3.zero;
                Vector3 bitangent=Vector3.Cross(shapeNormal[i],shapeTangent[i])*restTangent[i].w;
                for(int j=0;j<row.Bones.Length;++j)
                {
                    Matrix4x4 m=skin[row.Bones[j]];
                    float w=row.Weights[j];
                    p+=m.MultiplyPoint3x4(shapePosition[i])*w;
                    if(normals.Length!=0) n+=m.MultiplyVector(shapeNormal[i])*w;
                    if(tangents.Length!=0) { t+=m.MultiplyVector(shapeTangent[i])*w; bt+=m.MultiplyVector(bitangent)*w; }
                }
                int v=row.Index; positions[v]=p;
                limits.Encapsulate(p); limits.Encapsulate(toRoot.MultiplyPoint3x4(p));
                if(normals.Length!=0) { n.Normalize(); normals[v]=n; }
                if(tangents.Length!=0)
                {
                    t=(t-n*Vector3.Dot(n,t)).normalized;
                    float h=Vector3.Dot(Vector3.Cross(n,t),bt);
                    tangents[v]=new Vector4(t.x,t.y,t.z,h==0?restTangent[i].w:Mathf.Sign(h));
                }
            }
            Mesh.vertices=positions;
            if(normals.Length!=0) Mesh.normals=normals;
            if(tangents.Length!=0) Mesh.tangents=tangents;
            renderer.localBounds=limits;
            submitted=true;
        }

        // A 5.6 ME copy contains posed vertices and an identity helper, not S.
        // Authenticate it against the last submission, then rebuild a private rest
        // mesh. Never feed already posed exception vertices back into skinning.
        Mesh RecoverRestMesh(Mesh copy)
        {
            if(!submitted || !copy.isReadable || copy.vertexCount!=positions.Length ||
                !WeightAttachment.SameBytes(WeightAttachment.MeshLayout(copy),WeightAttachment.MeshLayout(Mesh)))
                return null;
            var a=copy.bindposes; var b=Mesh.bindposes;
            if(a.Length!=b.Length) return null;
            for(int j=0;j<a.Length;++j) for(int k=0;k<16;++k) if(a[j][k]!=b[j][k]) return null;
            var cw=copy.boneWeights; var hw=Mesh.boneWeights;
            if(cw.Length!=hw.Length) return null;
            for(int i=0;i<cw.Length;++i) if(!cw[i].Equals(hw[i])) return null;
            var cp=copy.vertices; var cn=copy.normals; var ct=copy.tangents;
            var sw=original.boneWeights;
            for(int i=0;i<attachment.Rows.Length;++i)
            {
                var row=attachment.Rows[i]; int v=row.Index;
                cp[v]=restPosition[i];cw[v]=sw[v];
                if(ct.Length!=0){
                    if(tangents.Length==0 || !ct[v].Equals(tangents[v])) return null;
                    ct[v]=restTangent[i];
                }
                if(cn.Length==0) continue;
                if(normals.Length!=0 && cn[v].Equals(normals[v])) { cn[v]=restNormal[i]; continue; }
                // Undo the blended linear normal transform at the submitted pose.
                // Leave the live blendshape delta to be applied by Submit again.
                Matrix4x4 m=Matrix4x4.zero; m.m33=1;
                for(int j=0;j<row.Bones.Length;++j){
                    var bone=skin[row.Bones[j]]; float w=row.Weights[j];
                    for(int x=0;x<3;x++) for(int y=0;y<3;y++) m[x,y]+=bone[x,y]*w;
                }
                if(!(Mathf.Abs(m.determinant)>1e-12f)) return null;
                float scale=m.MultiplyVector(shapeNormal[i]).magnitude;
                cn[v]=m.inverse.MultiplyVector(cn[v]*(scale>1e-8f?scale:1))-(shapeNormal[i]-restNormal[i]);
                if(float.IsNaN(cn[v].sqrMagnitude)||float.IsInfinity(cn[v].sqrMagnitude)) return null;
            }
            var rest=Object.Instantiate(copy);
            try {
                rest.name=original.name; rest.vertices=cp; rest.boneWeights=cw; rest.bindposes=original.bindposes;
                if(cn.Length!=0) rest.normals=cn;
                if(ct.Length!=0) rest.tangents=ct;
                rest.bounds=original.bounds;
                RestoreShapes(copy,rest);
                return rest;
            }catch{Release(rest);throw;}
        }
        void RestoreShapes(Mesh copy,Mesh rest)
        {
            if(copy.blendShapeCount==0) return;
            rest.ClearBlendShapes();
            int nv=copy.vertexCount;
            var dp=new Vector3[nv]; var dn=new Vector3[nv]; var dt=new Vector3[nv];
            for(int s=0;s<copy.blendShapeCount;s++){
                string name=copy.GetBlendShapeName(s);int old=original.GetBlendShapeIndex(name);
                for(int f=0;f<copy.GetBlendShapeFrameCount(s);f++){
                    float w=copy.GetBlendShapeFrameWeight(s,f); Delta saved=null;
                    if(old>=0){
                        saved=Array.Find(shapes[old].Frames,d=>d.Weight==w && d.P!=null);
                        if(saved==null) throw new FormatException("Unknown hybrid morph frame: "+name);
                    }
                    copy.GetBlendShapeFrameVertices(s,f,dp,dn,dt);
                    for(int i=0;i<restPosition.Length;i++){
                        int v=attachment.Rows[i].Index;
                        if(!dp[v].Equals(Vector3.zero)||!dn[v].Equals(Vector3.zero)||!dt[v].Equals(Vector3.zero))
                            throw new FormatException("Foreign posed morph delta: "+name);
                        if(saved!=null){dp[v]=saved.P[i];dn[v]=saved.N[i];dt[v]=saved.T[i];}
                    }
                    rest.AddBlendShapeFrame(name,w,dp,dn,dt);
                }
            }
        }
        void PutRest(Mesh rest,Transform[] live)
        {
            var values=new float[renderer.sharedMesh.blendShapeCount];
            for(int s=0;s<values.Length;s++) values[s]=renderer.GetBlendShapeWeight(s);
            if(live.Length==originalBones.Length+1 && live[live.Length-1]==helper) Array.Resize(ref live,originalBones.Length);
            renderer.sharedMesh=rest; renderer.bones=live; renderer.quality=originalQuality; renderer.localBounds=originalBounds;
            for(int s=0;s<Math.Min(values.Length,rest.blendShapeCount);s++) renderer.SetBlendShapeWeight(s,values[s]);
        }
        public void Dispose()
        {
            bool keepHelper=false;
            if (renderer && Mesh && renderer.sharedMesh==Mesh) PutRest(original,renderer.bones);
            else if(renderer && helper && renderer.sharedMesh)
            {
                var copy=renderer.sharedMesh;
                var live=renderer.bones;
                if(Array.IndexOf(live,helper)>=0){
                    keepHelper=true;
                    try{
                        if(live.Length==originalBones.Length+1 && live[live.Length-1]==helper){
                            if(copy.isReadable && copy.bindposes.Length==originalBones.Length){
                                Array.Resize(ref live,originalBones.Length); renderer.bones=live; keepHelper=false;
                            }else{
                                var rest=RecoverRestMesh(copy);
                                if(rest){
                                    var lease=renderer.GetComponent<KkRestMeshLease>() ?? renderer.gameObject.AddComponent<KkRestMeshLease>();
                                    PutRest(rest,live); lease.Replace(rest); keepHelper=false;
                                }
                            }
                        }
                    }catch(Exception e){Debug.LogWarning("[SBCST] Leaving external KK mesh unchanged: "+e.Message);}
                }
            }
            if (Mesh) Release(Mesh);
            // An unrecognised external mesh may still index this transform. Its
            // lifetime is then the garment's, not the retiring skin's.
            if (helper && !keepHelper) Release(helper.gameObject);
        }
        static void Release(Object o)
        {
            if (Application.isPlaying) Object.Destroy(o); else Object.DestroyImmediate(o);
        }
    }

    internal sealed class KkRestMeshLease : MonoBehaviour
    {
        Mesh owned;
        internal void Replace(Mesh next){if(owned && owned!=next) Destroy(owned);owned=next;}
        void OnDestroy(){if(owned) Destroy(owned);}
    }
}
