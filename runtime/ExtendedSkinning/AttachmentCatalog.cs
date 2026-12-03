using System;
using System.Collections.Generic;
using System.Reflection;
using BepInEx.Bootstrap;
using UnityEngine;

namespace Sbcst.Skinning
{
    // The SX/1 TextAsset is the declaration. No per-item IDs, directory scans or prefab clones.
    internal sealed class AttachmentCatalog
    {
        internal const string SideloaderGuid="com.bepis.bepinex.sideloader";
        internal static readonly WeightAttachment[] Empty=new WeightAttachment[0];
        readonly Dictionary<string,WeightAttachment[]> cache=new Dictionary<string,WeightAttachment[]>(StringComparer.Ordinal);
        readonly Action<string> warn;
        readonly MethodInfo resolve;
        readonly PropertyInfo guid;
        delegate bool TryLoad(string asset,string bundle,Type type,out UnityEngine.Object value);
        readonly TryLoad quietLookup;

        internal AttachmentCatalog(Action<string> warn)
        {
            this.warn=warn;
            BepInEx.PluginInfo plugin;
            if(!Chainloader.PluginInfos.TryGetValue(SideloaderGuid,out plugin) || !plugin.Instance) return;
            var asm=plugin.Instance.GetType().Assembly;
            var uar=asm.GetType("Sideloader.AutoResolver.UniversalAutoResolver");
            if(uar!=null) resolve=uar.GetMethod("TryGetResolutionInfo",new[]{typeof(ChaListDefine.CategoryNo),typeof(int)});
            if(resolve!=null) guid=resolve.ReturnType.GetProperty("GUID");
            if(guid==null){warn("Sideloader item identity API unavailable; SX discovery disabled");return;}
            // Optional fast negative lookup on virtual bundles. Use the game's loader on older versions.
            var manager=asm.GetType("Sideloader.BundleManager");
            if(manager!=null) foreach(var m in manager.GetMethods(BindingFlags.Static|BindingFlags.Public|BindingFlags.NonPublic))
                if(m.Name=="TryGetObjectFromName" && !m.IsGenericMethod && m.GetParameters().Length==4)
                    quietLookup=(TryLoad)Delegate.CreateDelegate(typeof(TryLoad),m,false);
        }
        TextAsset ReadAsset(string bundle,string asset)
        {
            if(quietLookup==null) return CommonLib.LoadAsset<TextAsset>(bundle,asset,false);
            UnityEngine.Object value;
            return quietLookup(asset,bundle,typeof(TextAsset),out value) ? value as TextAsset : null;
        }
        internal WeightAttachment[] Lookup(ListInfoBase info)
        {
            if(guid==null) return Empty;
            var item=resolve.Invoke(null,new object[]{(ChaListDefine.CategoryNo)info.Category,info.Id});
            if(item==null) return Empty; // Stock garments are not opted in.
            var owner=(string)guid.GetValue(item,null);
            var bundle=info.GetInfo(ChaListDefine.KeyType.MainAB);var prefab=info.GetInfo(ChaListDefine.KeyType.MainData);
            if(string.IsNullOrEmpty(owner)||string.IsNullOrEmpty(bundle)||string.IsNullOrEmpty(prefab)) return Empty;
            string key=owner+"\n"+bundle+"\n"+prefab;
            WeightAttachment[] hit;
            if(cache.TryGetValue(key,out hit)) return hit;
            var attachments=new List<WeightAttachment>();
            var paths=new HashSet<string>(StringComparer.Ordinal);
            var ambiguous=new HashSet<string>(StringComparer.Ordinal);
            for(int n=1;n<=64;n++)
            {
                string name=prefab+"_sx"+(n==1?"":"_"+n);
                var file=ReadAsset(bundle,name);
                if(!file) break;
                try {
                    var a=WeightAttachment.Read(file.bytes);
                    if(a.Guid!=owner || a.Bundle!=bundle || a.Prefab!=prefab || string.IsNullOrEmpty(a.MeshName) || string.IsNullOrEmpty(a.Anchor))
                        throw new FormatException("Declared GUID, bundle, prefab or mesh identity mismatch");
                    if(!paths.Add(a.RendererPath)) { ambiguous.Add(a.RendererPath);throw new FormatException("Duplicate renderer path: "+a.RendererPath); }
                    if(a.Rows.Length>0) attachments.Add(a);
                }
                catch(Exception ex){warn("Skipping SX "+owner+"/"+name+": "+ex.Message);}
            }
            attachments.RemoveAll(a=>ambiguous.Contains(a.RendererPath));
            return cache[key]=attachments.Count==0?Empty:attachments.ToArray();
        }
    }
}
