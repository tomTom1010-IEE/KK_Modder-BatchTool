using System;
using System.Collections.Generic;
using Unity.Collections;
using UnityEngine;
using Object = UnityEngine.Object;

namespace Sbcst.Skinning
{
    public sealed class KksNativeSkin : IDisposable
    {
        readonly SkinnedMeshRenderer renderer;
        readonly Mesh original;
        readonly int originalCount;
        readonly SkinQuality originalQuality;
        public readonly Mesh Mesh;
        public readonly Transform[] Palette;
        public readonly int[] PaletteIndices;
        internal readonly AttachmentBinding Binding;
        internal readonly bool OwnsMesh;

        public KksNativeSkin(SkinnedMeshRenderer r,WeightAttachment data) : this(r,data,null,null) { }

        internal KksNativeSkin(SkinnedMeshRenderer r,WeightAttachment data,AttachmentBinding previous,Transform character)
        {
            renderer=r; original=r.sharedMesh; originalQuality=r.quality;
            Binding=AttachmentBinding.ForMesh(r,data,previous,character);
            Palette=Binding.Palette; PaletteIndices=Binding.Indices; originalCount=original.bindposes.Length;
            var rows=new Dictionary<int,WeightAttachment.Row>();
            foreach(var row in data.Rows) rows.Add(row.Index,row);
            var counts=original.GetBonesPerVertex();var weights=original.GetAllBoneWeights();
            bool complete=originalCount==Binding.Bones.Length;
            int offset=0;
            if(counts.Length!=original.vertexCount) throw new FormatException("Invalid vertex counts");
            for(int i=0;i<counts.Length;i++)
            {
                WeightAttachment.Row row;
                if(complete && rows.TryGetValue(i,out row) && !Matches(row,weights,offset,counts[i])) complete=false;
                for(int j=0;j<counts[i];j++)
                    if((uint)weights[offset+j].boneIndex>=(uint)originalCount) throw new FormatException("Invalid source bone index");
                offset+=counts[i];
            }
            if(offset!=weights.Length) throw new FormatException("Incomplete source weight stream");

            if(complete)
            {
                // ME (or the author) already supplied a complete mesh. Never write to or destroy it.
                Mesh=original;
                EnsureBones(character); r.quality=SkinQuality.Auto;
                return;
            }

            var newCounts=new byte[original.vertexCount];
            var items=new List<BoneWeight1>(weights.Length+rows.Count);
            offset=0;
            for(int i=0;i<newCounts.Length;i++)
            {
                WeightAttachment.Row row;
                if(rows.TryGetValue(i,out row)){
                    newCounts[i]=(byte)row.Bones.Length;
                    for(int j=0;j<row.Bones.Length;j++) items.Add(new BoneWeight1{boneIndex=PaletteIndices[row.Bones[j]],weight=row.Weights[j]});
                } else {
                    newCounts[i]=counts[i];
                    for(int j=0;j<counts[i];j++) items.Add(weights[offset+j]);
                }
                offset+=counts[i];
            }
            var oldBones=r.bones;
            var values=ShapeValues();
            Mesh=Object.Instantiate(original); OwnsMesh=true;
            try
            {
                Mesh.bindposes=Binding.Poses;
                using(var c=new NativeArray<byte>(newCounts,Allocator.Temp))
                using(var v=new NativeArray<BoneWeight1>(items.ToArray(),Allocator.Temp)) Mesh.SetBoneWeights(c,v);
                var rc=Mesh.GetBonesPerVertex();var rw=Mesh.GetAllBoneWeights();
                int stored=0;offset=0;
                for(int i=0;i<newCounts.Length;i++)
                {
                    if(rc[i]==0 || rc[i]>newCounts[i]) throw new FormatException("Stored influence count changed at "+i);
                    int matched=0;
                    for(int j=0;j<newCounts[i];j++){
                        var expected=items[offset+j];
                        int k=0;while(k<rc[i] && rw[stored+k].boneIndex!=expected.boneIndex) ++k;
                        if(k==rc[i]){
                            if(expected.weight>2f/65535f) throw new FormatException("Lost weight at "+i);
                        }else{
                            matched++;
                            if(Mathf.Abs(rw[stored+k].weight-expected.weight)>3f/65535f) throw new FormatException("Stored weight mismatch at "+i);
                        }
                    }
                    if(matched!=rc[i]) throw new FormatException("Unexpected bone at "+i);
                    offset+=newCounts[i];stored+=rc[i];
                }
                if(stored!=rw.Length) throw new FormatException("Incomplete native weight stream");
                r.bones=Binding.Bones;r.sharedMesh=Mesh;r.quality=SkinQuality.Auto;RestoreShapes(values);
            }
            catch {
                if(r.sharedMesh==Mesh){r.sharedMesh=original;RestoreShapes(values);}
                r.bones=oldBones;r.quality=originalQuality;Object.Destroy(Mesh);throw;
            }
        }
        bool Matches(WeightAttachment.Row row,NativeArray<BoneWeight1> weights,int start,int count)
        {
            if(count==0 || count>row.Bones.Length) return false;
            int matched=0;
            for(int j=0;j<row.Bones.Length;j++)
            {
                int index=PaletteIndices[row.Bones[j]],k=0;
                while(k<count && weights[start+k].boneIndex!=index) ++k;
                if(k==count){if(row.Weights[j]>2f/65535f) return false;}
                else {if(Mathf.Abs(weights[start+k].weight-row.Weights[j])>3f/65535f) return false; matched++;}
            }
            return matched==count;
        }
        internal bool EnsureBones(Transform character)
        {
            var live=renderer.bones;
            if(live.Length==Binding.Bones.Length && Binding.Matches(live,live.Length,character)) return false;
            Binding.Remap(live,live.Length,character);
            renderer.bones=Binding.Bones;
            return true;
        }
        float[] ShapeValues()
        {
            int n=renderer.sharedMesh.blendShapeCount;
            if(n==0) return null;
            var values=new float[n];
            for(int i=0;i<n;i++) values[i]=renderer.GetBlendShapeWeight(i);
            return values;
        }
        void RestoreShapes(float[] values)
        {
            if(values!=null) for(int i=0;i<values.Length;i++)
                if(renderer.GetBlendShapeWeight(i)!=values[i]) renderer.SetBlendShapeWeight(i,values[i]);
        }
        public void Dispose()
        {
            if(renderer && renderer.sharedMesh==Mesh)
            {
                if(OwnsMesh && original){
                    var live=renderer.bones;var values=ShapeValues();
                    if(live.Length>originalCount) Array.Resize(ref live,originalCount);
                    renderer.sharedMesh=original;renderer.bones=live;RestoreShapes(values);
                }
                if(renderer.quality==SkinQuality.Auto) renderer.quality=originalQuality;
            }
            if(OwnsMesh && Mesh) Object.Destroy(Mesh);
        }
    }
}
