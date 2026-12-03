using System;
using System.Collections.Generic;
using System.IO;
using System.Security.Cryptography;
using UnityEngine;

namespace Sbcst.Skinning
{
    public sealed class WeightAttachment
    {
        public const string Signature = "SBCST-SX/1";
        [System.Runtime.InteropServices.StructLayout(System.Runtime.InteropServices.LayoutKind.Explicit)]
        struct FloatBits
        {
            [System.Runtime.InteropServices.FieldOffset(0)] public uint Bits;
            [System.Runtime.InteropServices.FieldOffset(0)] public float Value;
        }
        public string Guid, Bundle, Prefab, RendererPath, MeshName, Anchor;
        public byte[] Layout;
        public int VertexCount;
        public string[] BonePaths;
        public Matrix4x4[] Bindposes;
        public Row[] Rows;

        public sealed class Row
        {
            public int Index, Source;
            public int[] Bones;
            public float[] Weights;
        }

        public static byte[] MeshLayout(Mesh mesh)
        {
            using (var buffer = new MemoryStream())
            using (var w = new BinaryWriter(buffer))
            using (var sha = SHA256.Create())
            {
                w.Write(mesh.vertexCount);
                foreach (var p in mesh.vertices)
                {
                    w.Write(p.x == 0 ? 0f : p.x);
                    w.Write(p.y == 0 ? 0f : p.y);
                    w.Write(p.z == 0 ? 0f : p.z);
                }
                w.Write(mesh.subMeshCount);
                for (int s = 0; s < mesh.subMeshCount; ++s)
                {
                    int[] indices = mesh.GetTriangles(s);
                    w.Write(indices.Length);
                    foreach (int i in indices) w.Write(i);
                }
                w.Flush();
                return sha.ComputeHash(buffer.ToArray());
            }
        }

        public byte[] Encode()
        {
            using (var stream = new MemoryStream())
            using (var w = new BinaryWriter(stream))
            using (var sha = SHA256.Create())
            {
                w.Write(Signature); w.Write(Guid); w.Write(Bundle); w.Write(Prefab);
                w.Write(RendererPath); w.Write(MeshName); w.Write(Anchor); w.Write(VertexCount);
                w.Write(Layout); w.Write(BonePaths.Length);
                for (int i = 0; i < BonePaths.Length; ++i)
                {
                    w.Write(BonePaths[i]);
                    for (int j = 0; j < 16; ++j) w.Write(Bindposes[i][j]);
                }
                w.Write(Rows.Length);
                foreach (var r in Rows)
                {
                    w.Write(r.Index); w.Write(r.Source); w.Write((byte)r.Bones.Length);
                    for (int j = 0; j < r.Bones.Length; ++j) { w.Write(r.Bones[j]); w.Write(r.Weights[j]); }
                }
                w.Flush();
                w.Write(sha.ComputeHash(stream.ToArray()));
                return stream.ToArray();
            }
        }

        public static bool SameBytes(byte[] a, byte[] b)
        {
            if (a.Length != b.Length) return false;
            for (int i = 0; i < a.Length; ++i) if (a[i] != b[i]) return false;
            return true;
        }

        public static WeightAttachment Read(byte[] data)
        {
            if (data == null || data.Length < 64) throw new FormatException("Truncated SX attachment");
            int length = data.Length - 32;
            using (var sha = SHA256.Create())
            {
                byte[] hash = sha.ComputeHash(data, 0, length);
                for (int i = 0; i < hash.Length; ++i)
                    if (data[length+i] != hash[i]) throw new FormatException("SX checksum mismatch");
            }
            using (var stream = new MemoryStream(data, 0, length))
            using (var r = new BinaryReader(stream))
            {
                if (r.ReadString() != Signature) throw new FormatException("Unknown SX format");
                var a = new WeightAttachment();
                a.Guid = r.ReadString(); a.Bundle = r.ReadString(); a.Prefab = r.ReadString();
                a.RendererPath = r.ReadString(); a.MeshName = r.ReadString(); a.Anchor = r.ReadString();
                a.VertexCount = Count(r, 1, 16000000); a.Layout = r.ReadBytes(32);
                int n = Count(r, 1, 65535);
                a.BonePaths = new string[n]; a.Bindposes = new Matrix4x4[n];
                var paths = new HashSet<string>(StringComparer.Ordinal);
                for (int i = 0; i < n; ++i)
                {
                    a.BonePaths[i] = r.ReadString();
                    if (!paths.Add(a.BonePaths[i])) throw new FormatException("Duplicate SX bone path");
                    for (int j = 0; j < 16; ++j)
                    {
                        float v = r.ReadSingle();
                        if (float.IsNaN(v) || float.IsInfinity(v)) throw new FormatException("Invalid bindpose");
                        a.Bindposes[i][j] = v;
                    }
                }
                int nr = Count(r, 0, Math.Min(a.VertexCount,length / 10));
                a.Rows = new Row[nr];
                var indices = new HashSet<int>();
                for (int i = 0; i < nr; ++i)
                {
                    var row = new Row(); a.Rows[i] = row;
                    row.Index = Count(r, 0, a.VertexCount-1); row.Source = Count(r, 0, int.MaxValue);
                    int k = r.ReadByte();
                    if (!indices.Add(row.Index) || k == 0) throw new FormatException("Invalid SX row");
                    row.Bones = new int[k]; row.Weights = new float[k];
                    var used = new HashSet<int>();
                    double sum = 0;
                    uint previous = 0x3f800000;
                    for (int j = 0; j < k; ++j)
                    {
                        int bone = Count(r, 0, n-1);
                        uint bits = r.ReadUInt32();
                        // Compare positive IEEE encodings: Unity may flush valid subnormal inputs to zero during arithmetic.
                        if (!used.Add(bone) || bits == 0 || bits > previous)
                            throw new FormatException("Invalid SX influence");
                        previous = bits;
                        float w = new FloatBits { Bits=bits }.Value;
                        row.Bones[j] = bone; row.Weights[j] = w; sum += w;
                    }
                    if (Math.Abs(sum-1) > 0.00001) throw new FormatException("Unnormalized SX row");
                }
                if (stream.Position != length) throw new FormatException("Unexpected trailing SX data");
                return a;
            }
        }

        static int Count(BinaryReader reader, int min, int max)
        {
            int n = reader.ReadInt32();
            if (n < min || n > max) throw new FormatException("Invalid SX index/count");
            return n;
        }
    }
}
