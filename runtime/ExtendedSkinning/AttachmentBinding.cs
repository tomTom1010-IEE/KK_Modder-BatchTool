using System;
using System.Collections.Generic;
using UnityEngine;

namespace Sbcst.Skinning
{
    internal sealed class BonesPending : InvalidOperationException
    {
        internal BonesPending(string reason) : base(reason) { }
    }

    // Per-wearer index-to-path contract; poses are not binding-change notifications.
    public sealed class AttachmentBinding
    {
        public readonly Transform[] Palette, Bones;
        public readonly Matrix4x4[] Poses;
        public readonly int[] Indices;
        internal readonly int SourceCount;
        readonly string[] paths;
        readonly string anchorName;
        Transform anchor;
        string anchorInCharacter;
        string[] anchorParts;

        public AttachmentBinding(SkinnedMeshRenderer r,WeightAttachment data)
            : this(r,data,null) { CheckMesh(r.sharedMesh,data,false); }

        AttachmentBinding(SkinnedMeshRenderer r,WeightAttachment data,Transform character)
        {
            var source=r.bones;
            var poses=new List<Matrix4x4>(r.sharedMesh.bindposes);
            if(source.Length==0 || source.Length!=poses.Count) throw new BonesPending("Waiting for source bone table");
            SourceCount=source.Length; anchorName=data.Anchor;
            var bones=new List<Transform>(source);
            var keys=new List<string>();
            foreach(var t in source)
            {
                var a=Ancestor(t,anchorName);
                if(!a || (anchor && a!=anchor)) throw new BonesPending("Waiting for common SX anchor: "+anchorName);
                anchor=a;
                string path=RelativePath(a,t);
                if(keys.Contains(path) || FindUnique(a,path)!=t) throw new BonesPending("Ambiguous source bone: "+path);
                keys.Add(path);
            }
            Palette=new Transform[data.BonePaths.Length]; Indices=new int[Palette.Length];
            for(int j=0;j<Palette.Length;j++)
            {
                string path=data.BonePaths[j];
                Transform bone=FindUnique(anchor,path);
                if(!bone) throw new BonesPending("Missing SX bone: "+path);
                int i=keys.IndexOf(path);
                if(i<0) { i=bones.Count; bones.Add(bone); keys.Add(path); poses.Add(data.Bindposes[j]); }
                else CheckPose(poses[i],data.Bindposes[j]);
                Indices[j]=i; Palette[j]=bone;
            }
            paths=keys.ToArray(); Bones=bones.ToArray(); Poses=poses.ToArray();
            RememberAnchor(character);
        }

        internal static AttachmentBinding ForMesh(SkinnedMeshRenderer r,WeightAttachment data,AttachmentBinding prior,Transform character)
        {
            var mesh=r.sharedMesh;
            CheckMesh(mesh,data,prior!=null);
            if(prior==null) return new AttachmentBinding(r,data,character);
            var poses=mesh.bindposes;
            if(poses.Length!=prior.SourceCount && poses.Length!=prior.Poses.Length)
                throw new FormatException("Replacement bindpose count mismatch");
            for(int i=0;i<poses.Length;i++) CheckPose(poses[i],prior.Poses[i]);
            var live=r.bones;
            prior.Remap(live,live.Length,character);
            return prior;
        }
        static void CheckMesh(Mesh mesh,WeightAttachment data,bool known)
        {
            if(!mesh) throw new BonesPending("Waiting for source mesh");
            if(!mesh.isReadable || mesh.vertexCount!=data.VertexCount ||
                (!known && SourceName(mesh.name)!=SourceName(data.MeshName)) ||
                !WeightAttachment.SameBytes(WeightAttachment.MeshLayout(mesh),data.Layout))
                throw new FormatException("SX mesh identity mismatch");
        }
        static string SourceName(string name)
        {
            const string suffix="(Clone)";
            while(name.EndsWith(suffix,StringComparison.Ordinal)) name=name.Substring(0,name.Length-suffix.Length);
            return name;
        }
        static void CheckPose(Matrix4x4 a,Matrix4x4 b)
        {
            for(int k=0;k<16;k++)
                if(!(Mathf.Abs(a[k]-b[k])<=.0001f)) throw new FormatException("SX bindpose mismatch");
        }
        static Transform Ancestor(Transform t,string name)
        {
            while(t && t.name!=name) t=t.parent;
            return t;
        }
        static string RelativePath(Transform root,Transform t)
        {
            var parts=new List<string>();
            while(t && t!=root){parts.Add(t.name);t=t.parent;}
            if(!t) return null;
            parts.Reverse();return string.Join("/",parts.ToArray());
        }
        static Transform QuickFind(Transform root,string path)
        {
            return !root || path.Length==0 ? root : root.Find(path);
        }
        internal static Transform FindUnique(Transform root,string path)
        {
            if(!root || path.Length==0) return root;
            foreach(string part in path.Split('/'))
            {
                if(part.Length==0 || part=="." || part=="..") throw new FormatException("Invalid relative SX path: "+path);
                Transform next=null;
                for(int i=0;i<root.childCount;i++)
                {
                    var t=root.GetChild(i);
                    if(t.name!=part) continue;
                    if(next) throw new BonesPending("Ambiguous SX path: "+path);
                    next=t;
                }
                if(!next) return null;
                root=next;
            }
            return root;
        }
        void RememberAnchor(Transform character)
        {
            if(character && anchor.IsChildOf(character)){
                anchorInCharacter=RelativePath(character,anchor);
                anchorParts=anchorInCharacter.Length==0?new string[0]:anchorInCharacter.Split('/');
            }
        }
        bool InWearer(Transform candidate,Transform character)
        {
            return candidate && (!character || anchorInCharacter==null || candidate.IsChildOf(character));
        }
        bool DetachedCurrent(Transform candidate,Transform character)
        {
            // External pose tools can park the active rig in world space. Only
            // honour this renderer's already known rig, never another character's.
            return character && candidate && candidate==anchor && !candidate.GetComponentInParent<ChaControl>();
        }
        bool AtRememberedPath(Transform t,Transform character)
        {
            // Another equipped item may have implanted an identically named rig.
            // Test the actual ancestor chain, not Find's first matching sibling.
            for(int i=anchorParts.Length-1;i>=0;i--){
                if(!t || t.name!=anchorParts[i]) return false;
                t=t.parent;
            }
            return t==character;
        }
        internal bool Matches(Transform[] live,int count,Transform character)
        {
            if(!anchor || anchor.name!=anchorName || count>Bones.Length) return false;
            if(character && anchorParts!=null && !AtRememberedPath(anchor,character)){
                if(QuickFind(character,anchorInCharacter) || InWearer(anchor,character) || !DetachedCurrent(anchor,character)) return false;
            }
            for(int i=0;i<count;i++) if(!live[i] || live[i]!=Bones[i]) return false;
            for(int i=0;i<paths.Length;i++) if(!Bones[i] || QuickFind(anchor,paths[i])!=Bones[i]) return false;
            return true;
        }

        // Missing old references may be repaired by path; never reinterpret a foreign index or guess by leaf name.
        internal void Remap(Transform[] live,int count,Transform character)
        {
            if(count!=SourceCount && count!=Bones.Length) throw new BonesPending("Waiting for rebound bone table");
            Transform a=null;bool external=false,sawCurrent=false;
            for(int i=0;i<count;i++)
            {
                var t=live[i]; if(!t) continue;
                var candidate=Ancestor(t,anchorName);
                if(!candidate || QuickFind(candidate,paths[i])!=t)
                {
                    if(t==Bones[i]) continue;
                    throw new BonesPending("Different bone at index "+i+": "+paths[i]);
                }
                if(a && a!=candidate) throw new BonesPending("Mixed old/new bone anchors");
                a=candidate;external|=t!=Bones[i];sawCurrent|=t==Bones[i];
            }
            if(!external && character && anchorParts!=null && !AtRememberedPath(a,character)){
                if(AtRememberedPath(anchor,character)) a=anchor;
                else{
                    // ModBoneImplantor may move the still-live rig from the garment
                    // to the body. Honour its references if no successor took its place.
                    var occupant=FindUnique(character,anchorInCharacter);
                    if(occupant) a=occupant;
                    else if(!InWearer(a,character) && !(sawCurrent && DetachedCurrent(a,character))) throw new BonesPending("Waiting for replacement anchor: "+anchorName);
                }
            }
            if(!a && anchor && anchor.name==anchorName) a=anchor;
            if(!InWearer(a,character) && !(sawCurrent && DetachedCurrent(a,character))) throw new BonesPending("Waiting for replacement anchor in current character: "+anchorName);
            var next=new Transform[Bones.Length];
            for(int i=0;i<next.Length;i++)
            {
                next[i]=FindUnique(a,paths[i]);
                if(!next[i]) throw new BonesPending("Missing rebound bone: "+paths[i]);
            }
            anchor=a; RememberAnchor(character);
            Array.Copy(next,Bones,next.Length);
            for(int i=0;i<Palette.Length;i++) Palette[i]=Bones[Indices[i]];
        }
        // Poll only dormant failures. A new reference/path wakes a bounded install attempt, not animation.
        internal static int Readiness(SkinnedMeshRenderer r,WeightAttachment data,Transform character,AttachmentBinding prior)
        {
            var live=r.bones; int hash=live.Length;Transform a=null;
            unchecked {
                foreach(var t in live){
                    hash=hash*31+(t?t.GetInstanceID():0);
                    if(!a && t) a=Ancestor(t,data.Anchor);
                }
                if(character && prior!=null && prior.anchorInCharacter!=null){
                    var occupant=QuickFind(character,prior.anchorInCharacter);
                    hash=hash*31+(occupant?occupant.GetInstanceID():0);
                    if(!a) a=occupant;
                }
                if(a) foreach(string path in prior==null?data.BonePaths:prior.paths){
                    var t=a;
                    if(path.Length!=0) foreach(string part in path.Split('/')){
                        hash=hash*31+t.childCount;
                        t=t.Find(part);
                        if(!t) break;
                    }
                    hash=hash*31+(t?t.GetInstanceID():0);
                }
            }
            return hash;
        }
    }
}
