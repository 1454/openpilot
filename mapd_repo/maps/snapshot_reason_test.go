package maps

import (
	"archive/tar"
	"bytes"
	"compress/gzip"
	"context"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"capnproto.org/go/capnp/v3"
	"pfeifer.dev/mapd/cereal/offline"
)

// One bad tile rejects a whole region, so the error must name it and why.
func TestRejectedRegionNamesTheBadTileAndReason(t *testing.T) {
	cells, err := expectedSnapshotTiles([4]float64{0, 0, 2, 2})
	if err != nil {
		t.Fatal(err)
	}
	tile := func(overlap float64, id int64) []byte {
		msg, seg, err := capnp.NewMessage(capnp.SingleSegment(nil))
		if err != nil {
			t.Fatal(err)
		}
		root, err := offline.NewRootOffline(seg)
		if err != nil {
			t.Fatal(err)
		}
		root.SetMaxLat(.25)
		root.SetMaxLon(.25)
		root.SetOverlap(overlap)
		ways, err := root.NewWays(1)
		if err != nil {
			t.Fatal(err)
		}
		way := ways.At(0)
		way.SetId(id)
		way.SetMaxLat(.25)
		way.SetMaxLon(.25)
		if _, err := way.NewNodes(2); err != nil {
			t.Fatal(err)
		}
		data, err := msg.MarshalPacked()
		if err != nil {
			t.Fatal(err)
		}
		return data
	}
	for _, tc := range []struct {
		name, want string
		data       []byte
	}{
		{"older overlap", "overlap 0.01, want overlap 0.001", tile(.01, 7)},
		{"no road id", "way 1 of 1 (id 0): no road id", tile(.001, 0)},
		{"damaged", "unpack: ", []byte("not a tile")},
	} {
		t.Run(tc.name, func(t *testing.T) {
			var archive bytes.Buffer
			gz := gzip.NewWriter(&archive)
			tw := tar.NewWriter(gz)
			if err := tw.WriteHeader(&tar.Header{Name: "offline/" + cells[0], Typeflag: tar.TypeReg, Mode: 0o644, Size: int64(len(tc.data))}); err != nil {
				t.Fatal(err)
			}
			if _, err := tw.Write(tc.data); err != nil {
				t.Fatal(err)
			}
			if err := tw.Close(); err != nil {
				t.Fatal(err)
			}
			if err := gz.Close(); err != nil {
				t.Fatal(err)
			}
			dir := t.TempDir()
			if err := os.Mkdir(filepath.Join(dir, "0"), 0o700); err != nil {
				t.Fatal(err)
			}
			if err := os.WriteFile(filepath.Join(dir, "0", "0.tar.gz"), archive.Bytes(), 0o600); err != nil {
				t.Fatal(err)
			}
			_, err := AdmitSnapshot(context.Background(), AdmitOptions{Root: t.TempDir(), Bounds: [4]float64{0, 0, 2, 2}, Overlap: .001,
				ArchiveDir: dir, SourceRevision: "test", UpstreamRevision: "test", SourceDigest: "test"})
			if err == nil || !strings.Contains(err.Error(), cells[0]) || !strings.Contains(err.Error(), tc.want) {
				t.Fatalf("want %q for %s, got %v", tc.want, cells[0], err)
			}
		})
	}
}
