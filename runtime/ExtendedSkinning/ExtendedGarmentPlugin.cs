using System;
using System.Collections.Generic;
using BepInEx;
using UnityEngine;
#if ORIGINAL_KK
using InstalledSkin = Sbcst.Skinning.KkHybridSkin;
#else
using InstalledSkin = Sbcst.Skinning.KksNativeSkin;
#endif

namespace Sbcst.Skinning
{
    [BepInPlugin("sbcst.garment.extendedskinning","SBCST extended garment skinning","0.2.0")]
    [BepInDependency(AttachmentCatalog.SideloaderGuid,BepInDependency.DependencyFlags.SoftDependency)]
    [BepInProcess("CharaStudio.exe")]
#if ORIGINAL_KK
    [BepInProcess("Koikatu.exe")]
    [BepInProcess("Koikatsu Party.exe")]
#else
    [BepInProcess("KoikatsuSunshine.exe")]
#endif
    [DefaultExecutionOrder(32000)]
    public sealed class ExtendedGarmentPlugin : BaseUnityPlugin
    {
        const int CheckEvery=12, IdlePoll=45, RetryLimit=7;
        sealed class Target
        {
            public WeightAttachment Data;
            public SkinnedMeshRenderer Renderer;
            public Mesh Candidate;
            public InstalledSkin Skin;
            public AttachmentBinding Known;
            public int CheckAt, Next, Attempts, Stamp;
            public bool Rejected;
            public void Release(){ if(Skin!=null){Skin.Dispose();Skin=null;} }
            public void Wake(){Next=0;Attempts=0;Rejected=false;}
        }
        sealed class Garment
        {
            public GameObject Root;
            public ListInfoBase Info;
            public Target[] Targets;
            public int Seen,LookupAt;
            public void Release(){if(Targets!=null) foreach(var t in Targets)t.Release();}
        }
        static readonly Target[] NoTargets=new Target[0];
        readonly Dictionary<int,Garment> garments=new Dictionary<int,Garment>();
        readonly List<int> retired=new List<int>();
        AttachmentCatalog catalog;
#if !ORIGINAL_KK
        bool qualityOwned;
        int qualityLevel;
        SkinWeights previous;
#endif
        void OnEnable(){Camera.onPreCull+=BeforeCull;}
        void OnDisable()
        {
            Camera.onPreCull-=BeforeCull;
            foreach(var g in garments.Values) g.Release();
            garments.Clear();retired.Clear();catalog=null;
#if !ORIGINAL_KK
            SetQuality(false);
#endif
        }
        void LateUpdate()
        {
            int frame=Time.frameCount;
            if(catalog==null) catalog=new AttachmentCatalog(s=>Logger.LogWarning(s));
#if ORIGINAL_KK
            var actors=Singleton<Manager.Character>.IsInstance()?Singleton<Manager.Character>.Instance.dictEntryChara:null;
#else
            var actors=Manager.Character.dictEntryChara;
#endif
            bool active=false;
            if(actors!=null) foreach(var kv in actors)
            {
                var c=kv.Value;if(!c) continue;
                var roots=c.objClothes;var infos=c.infoClothes;
                if(roots==null || infos==null) continue;
                for(int slot=0;slot<Math.Min(roots.Length,infos.Length);slot++)
                {
                    var root=roots[slot];var info=infos[slot];if(!root || info==null) continue;
                    int id=root.GetInstanceID();Garment g;
                    if(!garments.TryGetValue(id,out g) || g.Root!=root || g.Info!=info){
                        if(g!=null) g.Release();
                        garments[id]=g=new Garment{Root=root,Info=info};
                    }
                    g.Seen=frame;
                    if(g.Targets==null && frame>=g.LookupAt) Discover(g,frame);
                    if(g.Targets==null) continue;
                    foreach(var t in g.Targets){
                        try{Tick(g.Root,t,c.transform,frame);}
                        catch(Exception ex){Fallback(t,c.transform,frame,ex);}
                        active|=t.Skin!=null;
                    }
                }
            }
            foreach(var kv in garments) if(kv.Value.Seen!=frame||!kv.Value.Root) retired.Add(kv.Key);
            foreach(int id in retired){garments[id].Release();garments.Remove(id);}
            retired.Clear();
#if !ORIGINAL_KK
            SetQuality(active);
#endif
        }
        void Discover(Garment g,int frame)
        {
            g.LookupAt=frame+CheckEvery;
            try{
                var meta=g.Root.GetComponent<ListInfoComponent>();
                if(meta && (meta.data==null || meta.data.Id!=g.Info.Id || meta.data.Category!=g.Info.Category)) return;
                var data=catalog.Lookup(g.Info);
                if(data.Length==0){g.Targets=NoTargets;return;}
                g.Targets=new Target[data.Length];
                for(int i=0;i<data.Length;i++) g.Targets[i]=new Target{Data=data[i]};
            }catch(Exception ex){
                Logger.LogWarning("Skipping SX on "+g.Root.name+": "+ex.Message);g.Targets=NoTargets;
            }
        }
        void Tick(GameObject root,Target t,Transform character,int frame)
        {
            bool check=frame>=t.CheckAt;
            if(check){
                t.CheckAt=frame+CheckEvery;
                var node=t.Data.RendererPath.Length==0?root.transform:root.transform.Find(t.Data.RendererPath);
                if(!t.Renderer || !node || t.Renderer.transform!=node){
                    if(t.Renderer){t.Release();t.Renderer=null;t.Known=null;t.Candidate=null;t.Wake();}
                    if(!node){t.CheckAt=frame+IdlePoll;return;}
                    try { node=AttachmentBinding.FindUnique(root.transform,t.Data.RendererPath); }
                    catch(BonesPending){t.CheckAt=frame+IdlePoll;return;}
                    var renderers=node.GetComponents<SkinnedMeshRenderer>();
                    if(renderers.Length!=1){t.CheckAt=frame+IdlePoll;return;}
                    t.Release();t.Renderer=renderers[0];t.Known=null;t.Candidate=null;t.Wake();
                }
            }
            if(!t.Renderer){t.Release();return;}
            var mesh=t.Renderer.sharedMesh;
            if(t.Skin!=null && (!mesh || mesh!=t.Skin.Mesh)){
                t.Release();t.Candidate=null;t.Wake();
#if ORIGINAL_KK
                // A clone of a posed 5.6 hybrid is restored to rest space on release.
                mesh=t.Renderer.sharedMesh;
#endif
            }
            if(t.Skin==null)
            {
                if(!mesh) return;
                if(t.Candidate!=mesh){t.Candidate=mesh;t.Wake();}
                if(t.Rejected || frame<t.Next) return;
                if(t.Attempts>=RetryLimit){
                    t.Next=frame+IdlePoll;
                    int stamp=AttachmentBinding.Readiness(t.Renderer,t.Data,character,t.Known);
                    if(stamp==t.Stamp) return;
                    t.Wake();
                }
                t.Skin=new InstalledSkin(t.Renderer,t.Data,t.Known,character);
                t.Known=t.Skin.Binding;t.Wake();
                Logger.LogInfo("SX ready: "+t.Data.Guid+"/"+t.Data.Prefab+" -> "+t.Data.RendererPath);
            }
            else if(check && t.Skin.EnsureBones(character))
                Logger.LogDebug("Rebound SX palette: "+t.Data.RendererPath);
#if ORIGINAL_KK
            t.Renderer.quality=SkinQuality.Bone4;t.Skin.Submit();
#else
            t.Renderer.quality=SkinQuality.Auto;
#endif
        }
        void Fallback(Target t,Transform character,int frame,Exception ex)
        {
            t.Release();
            t.Candidate=t.Renderer?t.Renderer.sharedMesh:null;
            if(ex is BonesPending){
                if(t.Attempts==0) Logger.LogDebug("Waiting for SX "+t.Data.RendererPath+": "+ex.Message);
                if(t.Attempts<RetryLimit) t.Attempts++;
                t.Next=frame+(1<<Math.Min(t.Attempts-1,5));
                if(t.Attempts==RetryLimit && t.Renderer){
                    t.Stamp=AttachmentBinding.Readiness(t.Renderer,t.Data,character,t.Known);t.Next=frame+IdlePoll;
                    Logger.LogDebug("Paused SX retries until bones change: "+t.Data.RendererPath);
                }
            }else if(!t.Rejected){
                t.Rejected=true;Logger.LogWarning("Not applying SX at "+t.Data.RendererPath+": "+ex.Message);
            }
        }
        void BeforeCull(Camera cam)
        {
#if !ORIGINAL_KK
            bool active=false;
#endif
            foreach(var g in garments.Values)
            {
                if(g.Targets==null) continue;
                foreach(var t in g.Targets){
                    if(t.Skin==null || !t.Renderer || t.Renderer.sharedMesh!=t.Skin.Mesh) continue;
#if ORIGINAL_KK
                    try{t.Skin.Submit();}catch(Exception ex){Fallback(t,null,Time.frameCount,ex);}
#else
                    t.Renderer.quality=SkinQuality.Auto;active=true;
#endif
                }
            }
#if !ORIGINAL_KK
            SetQuality(active);
#endif
        }
#if !ORIGINAL_KK
        void SetQuality(bool active)
        {
            int level=QualitySettings.GetQualityLevel();
            if(active){
                if(!qualityOwned || level!=qualityLevel || QualitySettings.skinWeights!=SkinWeights.Unlimited)
                    previous=QualitySettings.skinWeights;
                qualityLevel=level;qualityOwned=true;
                if(QualitySettings.skinWeights!=SkinWeights.Unlimited) QualitySettings.skinWeights=SkinWeights.Unlimited;
            }else if(qualityOwned){
                if(level==qualityLevel && QualitySettings.skinWeights==SkinWeights.Unlimited) QualitySettings.skinWeights=previous;
                qualityOwned=false;
            }
        }
#endif
    }
}
