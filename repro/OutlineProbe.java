import java.nio.ByteBuffer;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.HexFormat;
import java.util.List;

import com.mojang.blaze3d.vertex.ByteBufferBuilder;
import com.mojang.blaze3d.vertex.DefaultVertexFormat;
import com.mojang.renderpearl.api.pipeline.PrimitiveTopology;
import fi.dy.masa.litematica.render.RenderUtils;
import fi.dy.masa.litematica.render.schematic.buffers.BufferBuilderSchematic;
import fi.dy.masa.malilib.util.data.Color4f;
import net.minecraft.SharedConstants;
import net.minecraft.client.resources.model.geometry.BakedQuad;
import net.minecraft.core.BlockPos;
import net.minecraft.nbt.NbtAccounter;
import net.minecraft.nbt.NbtIo;
import net.minecraft.server.Bootstrap;
import org.joml.Vector3f;

/** CPU-only probe of the actual outline writer. No client, graphics device or save. */
public final class OutlineProbe {
    private static final int X = 96, Y = 24, Z = 80;
    private static final Color4f COLOR = new Color4f(0.25f, 0.75f, 1f, 1f);

    private record Chunk(int x, int z, List<BlockPos> positions) {}

    private static boolean solid(long[] data, int x, int y, int z) {
        if (x < 0 || x >= X || y < 0 || y >= Y || z < 0 || z >= Z) return false;
        int i = (y * Z + z) * X + x;
        return ((data[i / 32] >>> (2 * (i % 32))) & 3) != 0;
    }

    private static List<Chunk> gallery(Path path) throws Exception {
        var root = NbtIo.readCompressed(path, NbtAccounter.create(1 << 20));
        var region = root.getCompoundOrEmpty("Regions").getCompoundOrEmpty("Gallery");
        var data = region.getLongArray("BlockStates").orElseThrow();
        if (data.length != X * Y * Z / 32) throw new IllegalArgumentException("Expected Gallery.litematic");
        var chunks = new ArrayList<Chunk>();
        int blocks = 0, exposed = 0;
        for (int cz = -1; cz <= 4; cz++) {
            for (int cx = -3; cx < 3; cx++) {
                var positions = new ArrayList<BlockPos>();
                for (int z = cz * 16 + 9; z < cz * 16 + 25; z++) {
                    for (int y = 0; y < Y; y++) {
                        for (int x = cx * 16 + 48; x < cx * 16 + 64; x++) {
                            if (!solid(data, x, y, z)) continue;
                            blocks++;
                            // Overlay culling checks all six neighbours, also across chunk boundaries.
                            if (solid(data,x-1,y,z) && solid(data,x+1,y,z) &&
                                solid(data,x,y-1,z) && solid(data,x,y+1,z) &&
                                solid(data,x,y,z-1) && solid(data,x,y,z+1)) continue;
                            positions.add(new BlockPos((x-48) & 15, y+128, (z-9) & 15));
                            exposed++;
                        }
                    }
                }
                chunks.add(new Chunk(cx, cz, positions));
            }
        }
        if (blocks != 38400 || exposed != 37281) throw new AssertionError("Unexpected fixture geometry");
        return chunks;
    }

    private static List<BakedQuad> cube() {
        var corners = new Vector3f[8];
        for (int i = 0; i < 8; i++) corners[i] = new Vector3f(i & 1, (i >> 1) & 1, i >> 2);
        int[][] faces = {{0,4,6,2}, {1,3,7,5}, {0,1,5,4}, {2,6,7,3}, {0,2,3,1}, {4,5,7,6}};
        var quads = new ArrayList<BakedQuad>();
        for (int[] f : faces) {
            // The outline writer only uses the four positions.
            quads.add(new BakedQuad(corners[f[0]], corners[f[1]], corners[f[2]], corners[f[3]],
                                    0L, 0L, 0L, 0L, null, null));
        }
        return quads;
    }

    private static void audit(Chunk chunk, ByteBuffer data, int indices) throws Exception {
        int lineSize = 4 * 24;
        if (data.remaining() != (indices / 6) * lineSize || indices % 6 != 0) {
            throw new AssertionError("Unexpected line format");
        }
        var raw = MessageDigest.getInstance("SHA-256");
        var first = MessageDigest.getInstance("SHA-256");
        var seen = new HashSet<ByteBuffer>();
        while (data.hasRemaining()) {
            byte[] line = new byte[lineSize];
            data.get(line);
            // The fourth byte of each packed normal is padding and may be uninitialized.
            for (int v = 0; v < 4; v++) line[24*v+19] = 0;
            raw.update(line);
            if (seen.add(ByteBuffer.wrap(line))) first.update(line);
        }
        System.out.println("OUTLINE " + chunk.x() + " " + chunk.z() + " " + chunk.positions().size() +
            " " + indices + " " + seen.size()*6 + " " + HexFormat.of().formatHex(raw.digest()) +
            " " + HexFormat.of().formatHex(first.digest()));
    }

    private static int emit(ByteBufferBuilder bytes, List<BakedQuad> quads, List<Chunk> chunks, boolean check)
            throws Exception {
        int indices = 0;
        for (var chunk : chunks) {
            var out = new BufferBuilderSchematic(bytes, PrimitiveTopology.LINES,
                                                  DefaultVertexFormat.POSITION_COLOR_NORMAL_LINE_WIDTH);
            for (var pos : chunk.positions()) {
                RenderUtils.renderDebugModelQuadFakeOutlines(pos, out, COLOR, 1f, quads);
            }
            try (var mesh = out.buildSchematicMeshOrThrow()) {
                int count = mesh.drawState().indexCount();
                if (check) audit(chunk, mesh.vertexBuffer().duplicate(), count);
                indices += count;
            }
        }
        return indices;
    }

    public static void main(String[] args) throws Exception {
        SharedConstants.tryDetectVersion();
        Bootstrap.bootStrap();
        var chunks = gallery(Path.of(args[0]));
        var quads = cube();
        int samples = Integer.parseInt(args[1]);
        if (samples < 0 || samples > 100) throw new IllegalArgumentException("Use 0–100 samples");
        try (var bytes = new ByteBufferBuilder(4 << 20)) {
            int indices = emit(bytes, quads, chunks, true);
            System.out.println("Gallery indices " + indices);
            if (samples == 0) return;
            // Only mesh construction and disposal. Exclude culling, hashing, uploads and rendering.
            for (int pass = -10; pass < samples; pass++) {
                long start = System.nanoTime();
                int count = emit(bytes, quads, chunks, false);
                long elapsed = System.nanoTime() - start;
                if (count != indices) throw new AssertionError("Unstable index count");
                if (pass >= 0) System.out.println("OUTLINE_NS " + elapsed);
            }
        }
    }
}
