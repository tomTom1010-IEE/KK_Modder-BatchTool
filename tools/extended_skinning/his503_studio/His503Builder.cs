using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using System.Globalization;
using UnityEngine;
using UnityEditor;
using Sbcst.Skinning;
using O=UnityEngine.Object;

public static class His503Builder {
    const string D="Assets/His503/", A="sbcst_his503", B="chara/sbcst/his503.unity3d";
    static Dictionary<int,KeyValuePair<string,float>[]> Rows(string path) {
        return File.ReadAllLines(path).Select(l=>l.Split('\t')).ToDictionary(v=>int.Parse(v[0]),
            v=>v.Skip(1).Select(s=>s.Split('=')).Select(x=>new KeyValuePair<string,float>(x[0],path.EndsWith("exceptions.tsv")?BitConverter.ToSingle(BitConverter.GetBytes(uint.Parse(x[1])),0):float.Parse(x[1],CultureInfo.InvariantCulture))).ToArray());
    }
    public static void Build() {
        string round=Environment.GetEnvironmentVariable("HIS503_BUILD");
        var imp=(ModelImporter)AssetImporter.GetAtPath(D+"S.fbx");
        imp.isReadable=true;imp.importMaterials=false;imp.meshCompression=ModelImporterMeshCompression.Off;
        imp.generateSecondaryUV=false;imp.SaveAndReimport();
        var root=new GameObject(A);var state=new GameObject("n_bot_a");state.transform.SetParent(root.transform,false);
        var model=O.Instantiate(AssetDatabase.LoadAssetAtPath<GameObject>(D+"S.fbx"));model.transform.SetParent(state.transform,false);
        var r=model.GetComponentsInChildren<SkinnedMeshRenderer>(true).Single();
        var mesh=O.Instantiate(r.sharedMesh);mesh.name="His503Study31";var uv=mesh.uv2;
        var S=Rows(Path.Combine(round,"stock.tsv"));var E=Rows(Path.Combine(round,"exceptions.tsv"));
        var all=model.GetComponentsInChildren<Transform>(true);var anchor=all.Single(t=>t.name=="cf_j_root");
        var palette=S.Values.Concat(E.Values).SelectMany(v=>v.Select(x=>x.Key)).Distinct().OrderBy(n=>n,StringComparer.Ordinal).Select(n=>all.Single(t=>t.name==n)).ToArray();
        var names=palette.Select(t=>t.name).ToList();var pos=mesh.bindposes;var orig=r.bones;
        var bind=palette.Select(t=>Array.IndexOf(orig,t)>=0?pos[Array.IndexOf(orig,t)]:t.worldToLocalMatrix*r.transform.localToWorldMatrix).ToArray();
        var ws=new BoneWeight[mesh.vertexCount];var ex=new List<WeightAttachment.Row>();var ids=new int[ws.Length];
        for(int i=0;i<ws.Length;i++){
            int id=Mathf.FloorToInt(uv[i].x*256)+256*Mathf.FloorToInt(uv[i].y*256);ids[i]=id;
            var w=S[id].OrderByDescending(x=>x.Value).ToArray();BoneWeight bw=new BoneWeight();
            for(int j=0;j<w.Length;j++){int n=names.IndexOf(w[j].Key);float a=w[j].Value;
                switch(j){case 0:bw.boneIndex0=n;bw.weight0=a;break;case 1:bw.boneIndex1=n;bw.weight1=a;break;case 2:bw.boneIndex2=n;bw.weight2=a;break;case 3:bw.boneIndex3=n;bw.weight3=a;break;default:throw new Exception("not S");}}
            ws[i]=bw;if(E.ContainsKey(id)) ex.Add(new WeightAttachment.Row{Index=i,Source=id,Bones=E[id].Select(x=>names.IndexOf(x.Key)).ToArray(),Weights=E[id].Select(x=>x.Value).ToArray()});
        }
        if(ids.Distinct().Count()!=16761 || ex.Select(x=>x.Source).Distinct().Count()!=5615) throw new Exception("source ID coverage");
        File.WriteAllLines(Path.Combine(round,"unity-source-ids.txt"),ids.Select(x=>x.ToString()).ToArray());
        AssetDatabase.DeleteAsset(D+"Skirt.asset");AssetDatabase.DeleteAsset(D+"Skirt.mat");
        mesh.boneWeights=ws;mesh.bindposes=bind;r.bones=palette;r.sharedMesh=mesh;AssetDatabase.CreateAsset(mesh,D+"Skirt.asset");
        var diag=AssetDatabase.LoadAssetAtPath<Shader>(D+"PleatDiagnostic.shader");
        var mat=new Material(diag ? diag : Shader.Find("Standard"));AssetDatabase.CreateAsset(mat,D+"Skirt.mat");r.sharedMaterial=mat;
        var cloth=root.AddComponent<ChaClothesComponent>();cloth.rendNormal01=new Renderer[]{r};
        cloth.rendNormal02=cloth.rendAlpha01=cloth.rendAlpha02=new Renderer[0];
        foreach(var side in new[]{"L","R"}){
            var chain=all.Single(t=>t.name=="skirt_root_"+side);
            var marker=root.AddComponent<ModBoneImplantor.BoneImplantProcess>();marker.trfSrc=chain;marker.trfDst=chain.parent;
            var db=root.AddComponent<DynamicBone>();db.m_Root=chain;db.m_EndLength=.15f;db.m_UpdateRate=60;
            db.m_Elasticity=.12f;db.m_Stiffness=.1f;db.m_Damping=.14f;db.m_Inert=.2f;
        }
        var info=new WeightAttachment{Guid="SBCST.Tests.His503",Bundle=B,Prefab=A,MeshName=mesh.name,Anchor=anchor.name,
            RendererPath=AnimationUtility.CalculateTransformPath(r.transform,root.transform),VertexCount=mesh.vertexCount,Layout=WeightAttachment.MeshLayout(mesh),
            BonePaths=palette.Select(t=>AnimationUtility.CalculateTransformPath(t,anchor)).ToArray(),Bindposes=bind,Rows=ex.ToArray()};
        var bytes=info.Encode();WeightAttachment.Read(bytes);
        File.WriteAllBytes(D+A+"_sx.bytes",bytes);AssetDatabase.ImportAsset(D+A+"_sx.bytes");
        PrefabUtility.CreatePrefab(D+A+".prefab",root);AssetDatabase.SaveAssets();
        var probe="Assets/Mods/SBCSTFiveBoneProbe/";
        var files=new[]{D+A+".prefab",D+A+"_sx.bytes",probe+"probe_main.png",probe+"probe_mask.png",probe+"probe_thumb.png"};
        string dest=Path.Combine(round,"bundle");Directory.CreateDirectory(dest);
        var manifest=BuildPipeline.BuildAssetBundles(dest,new[]{new AssetBundleBuild{assetBundleName=B,assetNames=files}},BuildAssetBundleOptions.UncompressedAssetBundle,BuildTarget.StandaloneWindows);
        if(!manifest)throw new Exception("bundle failed");
        Debug.Log("His503 built "+ws.Length+" imported vertices; SX "+ex.Count);O.DestroyImmediate(root);
    }
}
