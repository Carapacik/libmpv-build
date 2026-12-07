import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from build import (
    BuildOS, BuildTarget, BuildVariant, get_target_env, target_dependencies, get_flags,
    get_ldflags, get_patch_files, verify_darwin_links, verify_videotoolbox,
)


ROOT = Path(__file__).resolve().parents[1]
APPLE = [target for target in BuildTarget if target.build_os in (BuildOS.MACOS, BuildOS.IOS)]


class DarwinVideoTests(unittest.TestCase):
    def test_video_flags(self):
        for target in APPLE:
            with self.subTest(target=target):
                video = BuildVariant.VIDEO
                ffmpeg = get_flags(ROOT, "ffmpeg", target, video)
                mpv = get_flags(ROOT, "mpv", target, video)
                link = get_ldflags(ROOT, "mpv", target, video)
                self.assertIn("--enable-videotoolbox", ffmpeg)
                self.assertIn("--enable-decoder=prores", ffmpeg)
                self.assertIn("--enable-libdav1d", ffmpeg)
                for codec in ("av1", "h263", "h264", "hevc", "mpeg1", "mpeg2", "mpeg4", "prores", "vp9"):
                    self.assertIn(f"--enable-hwaccel={codec}_videotoolbox", ffmpeg)
                self.assertNotIn("--enable-gpl", ffmpeg)
                self.assertIn("-Dgpl=false", mpv)
                mac = target.build_os == BuildOS.MACOS
                self.assertEqual("-Dvideotoolbox-gl=enabled" in mpv, mac)
                self.assertEqual("-Dios-gl=enabled" in mpv, not mac)
                self.assertNotIn("-Dgl-cocoa=enabled", mpv)
                self.assertEqual("-Dcocoa=disabled" in mpv, mac)
                mpv_patches = get_patch_files(ROOT, "mpv", target, video)
                self.assertEqual(any("host-cgl" in p.name for p in mpv_patches), mac)
                self.assertIn("-Dplain-gl=enabled", mpv)
                self.assertIn("-framework CoreVideo", link)
                self.assertIn("-framework IOSurface" if mac else "-framework OpenGLES", link)
                self.assertNotIn("-Dvideotoolbox-pl=enabled", mpv)
                self.assertNotIn("-Dvulkan=enabled", mpv)
                self.assertNotIn("--enable-vulkan", ffmpeg)
                placebo = get_flags(ROOT, "libplacebo", target, video)
                self.assertIn("-Dopengl=enabled", placebo)
                self.assertIn("-Dvulkan=disabled", placebo)
                self.assertIn("-Dglslang=disabled", placebo)
                self.assertIn("-Dshaderc=disabled", placebo)
                patches = get_patch_files(ROOT, "ffmpeg", target, video)
                self.assertEqual(any("ios-hdr" in p.name for p in patches), not mac)

    def test_dependencies(self):
        for variant in BuildVariant:
            for os in (BuildOS.IOS, BuildOS.MACOS):
                with self.subTest(os=os, variant=variant):
                    target = next(t for t in APPLE if t.build_os == os)
                    names = {d.name for d in target_dependencies(ROOT, target, variant)}
                    self.assertTrue({"libplacebo", "vulkan-headers", "mpv", "ffmpeg"} <= names)
                    self.assertFalse({"moltenvk-ios", "moltenvk-macos", "glslang",
                                      "vulkan-loader", "shaderc"} & names)

    def test_combined_video(self):
        for target in APPLE:
            with self.subTest(target=target):
                enabled = target.build_os == BuildOS.MACOS or target == BuildTarget.IOS_ARM64
                video = BuildVariant.VIDEO
                names = [d.name for d in target_dependencies(ROOT, target, video, True)]
                self.assertEqual("glslang" in names, enabled)
                self.assertEqual(f"moltenvk-{target.build_os}" in names, enabled)
                if enabled:
                    self.assertLess(names.index("vulkan-headers"), names.index("ffmpeg"))
                mpv = get_flags(ROOT, "mpv", target, video, True)
                ffmpeg = get_flags(ROOT, "ffmpeg", target, video, True)
                pl = get_flags(ROOT, "libplacebo", target, video, True)
                self.assertIn("-Dplain-gl=enabled", mpv)
                self.assertIn("-Dopengl=enabled", pl)
                self.assertIn("--enable-videotoolbox", ffmpeg)
                self.assertEqual("-Dvulkan=enabled" in mpv, enabled)
                self.assertEqual("-Dvideotoolbox-pl=enabled" in mpv, enabled)
                self.assertEqual("-Dvulkan=enabled" in pl, enabled)
                self.assertEqual("-Dglslang=enabled" in pl, enabled)
                self.assertEqual("--enable-vulkan" in ffmpeg, enabled)

    @patch("build.darwin_xcrun", return_value="/sdk/bin/clang")
    @patch("build.darwin_sdk_path", return_value="/sdk")
    def test_deployment_targets(self, sdk, xcrun):
        for target in APPLE:
            versions = ("10.15", "12.0") if target.build_os == BuildOS.MACOS else ("14.0", "15.0")
            for modern, version in enumerate(versions):
                env = get_target_env(ROOT, target, ROOT, bool(modern))
                for key in ("CFLAGS", "CXXFLAGS", "OBJCFLAGS", "LDFLAGS"):
                    self.assertIn(f"-version-min={version}", env[key])

    def test_framework_links(self):
        output = (
            "Mpv.framework/Mpv:\n"
            "\t@rpath/Mpv.framework/Mpv (compatibility version 2.0.0, current version 2.0.0)\n"
            "\t/usr/lib/libSystem.B.dylib (compatibility version 1.0.0, current version 1.0.0)\n"
            "\t/System/Library/Frameworks/CoreVideo.framework/CoreVideo (compatibility version 1.0.0)\n"
        )
        verify_darwin_links(output)
        with self.assertRaisesRegex(SystemExit, "install name"):
            verify_darwin_links(output.replace("@rpath/Mpv.framework/Mpv", "/tmp/libmpv.dylib"))
        for library in ("@rpath/libavcodec.dylib", "/opt/homebrew/lib/libass.dylib"):
            with self.assertRaisesRegex(SystemExit, "unbundled"):
                verify_darwin_links(output + f"\t{library} (compatibility version 1.0.0)\n")

    def test_audio_stays_separate(self):
        for target in APPLE:
            with self.subTest(target=target):
                for name in ("ffmpeg", "mpv"):
                    flags = get_flags(ROOT, name, target, BuildVariant.AUDIO)
                    self.assertFalse(any("videotoolbox" in flag or "prores" in flag for flag in flags))

    def test_configure_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp)
            header = src / "config_components.h"
            args = ["--enable-hwaccel=av1_videotoolbox", "--enable-hwaccel=vp9_videotoolbox"]
            header.write_text("#define CONFIG_AV1_VIDEOTOOLBOX_HWACCEL 1\n"
                              "#define CONFIG_VP9_VIDEOTOOLBOX_HWACCEL 0\n")
            with self.assertRaisesRegex(SystemExit, "vp9_videotoolbox"):
                verify_videotoolbox(src, args)
            verify_videotoolbox(src, args[:1])
            with self.assertRaisesRegex(SystemExit, "hevc_videotoolbox"):
                verify_videotoolbox(src, ["--enable-hwaccel=hevc_videotoolbox"])
