Shader "SBCST/His503PleatDiagnostic" {
Properties { _MainTex("Texture",2D)="white"{} }
SubShader { Tags { "RenderType"="Opaque" } Pass {
Cull Off
CGPROGRAM
#pragma vertex vert
#pragma fragment frag
#include "UnityCG.cginc"
struct V { float4 pos:SV_POSITION; float3 normal:TEXCOORD0; };
V vert(float4 p:POSITION,float3 n:NORMAL){ V o; o.pos=UnityObjectToClipPos(p);o.normal=mul((float3x3)UNITY_MATRIX_IT_MV,n);return o; }
fixed4 frag(V i):SV_Target {float3 n=normalize(i.normal);float tone=.22+.75*abs(dot(n,normalize(float3(.55,.72,.42))));
 return float4(float3(.96,.74,.5)*tone,1);}
ENDCG
} }
}
