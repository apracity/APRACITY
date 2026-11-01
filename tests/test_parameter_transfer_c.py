"""Compile and run the portable CP1 endpoint as a separate executable."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from controllab.core.control_core import Config
from controllab.io.parameter_transfer import decode_frame, encode_frame, values_payload, parse_values

HARNESS = r'''
#include "clab_parameters.h"
#include <stdio.h>
#include <string.h>
static clab_pid_parameters active={5,.01,1.6,5,0,.02,1,0,0,3,1,0,0};
static int mode=0, applications=0;
static int apply(const clab_pid_parameters *p,void *u) {
  (void)u; ++applications; if(mode==1) return -1; active=*p;
  active.kp=(float)active.kp; active.dt=(float)active.dt;
  if(mode==2) active.kp+=1; return 0;
}
static int get(clab_pid_parameters *p,void *u) {(void)u;*p=active;return 0;}
static int writer(const char *s,size_t n,void *u) {(void)u; return fwrite(s,1,n,stdout)==n?0:-1;}
int main(int argc,char **argv) {
  char line[4096]; if(argc>1) mode=argv[1][0]-'0';
  while(fgets(line,sizeof(line),stdin)) clab_parameters_handle(line,strlen(line),mode==3?NULL:apply,get,writer,NULL);
  fprintf(stderr,"applications=%d",applications); return 0;
}
'''


class ParameterTransferCTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        known = Path("D:/tools/JetBrains/CLion 2025.3.2/bin/mingw/bin/gcc.exe")
        compiler = str(known) if known.exists() else shutil.which("gcc")
        if not compiler:
            raise unittest.SkipTest("gcc unavailable; CP1 firmware SDK not compiled")
        cls.directory = tempfile.TemporaryDirectory()
        folder = Path(cls.directory.name)
        (folder/"main.c").write_text(HARNESS)
        cls.exe = folder/"params.exe"
        sdk = Path(__file__).resolve().parents[1]/"resources"/"telemetry"
        cls.env = dict(os.environ)
        cls.env["PATH"] = str(Path(compiler).parent)+os.pathsep+cls.env.get("PATH", "")
        subprocess.run([compiler, "-std=c99", "-I", str(sdk), str(folder/"main.c"), str(sdk/"clab_parameters.c"), str(sdk/"clab_telemetry.c"), "-lm", "-o", str(cls.exe)], env=cls.env, check=True, capture_output=True, timeout=40)

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def exchange(self, frames, mode="0"):
        result = subprocess.run([str(self.exe), mode], input=b"".join(frames), env=self.env, capture_output=True, timeout=5, check=True)
        return [decode_frame(line) for line in result.stdout.splitlines()], result.stderr.decode()

    def test_compiled_endpoint_caps_atomic_set_ack_and_real_get(self):
        frames = [encode_frame("a", "CAPS"), encode_frame("b", "SET", values_payload(Config(kp=2.3), 37)), encode_frame("c", "GET")]
        replies, counts = self.exchange(frames)
        self.assertEqual(replies[0], ("a", "CAPS", "PID1"))
        self.assertEqual(replies[1], ("b", "ACK", "revision=37"))
        revision, values = parse_values(replies[2][2])
        self.assertEqual(revision, 37)
        self.assertAlmostEqual(values["kp"], 2.3, places=6)
        self.assertEqual(counts, "applications=1")

    def test_missing_hooks_rejected_application_and_wrong_readback_never_ack(self):
        frame = encode_frame("b", "SET", values_payload(Config(), 37))
        for mode in ("1", "2", "3"):
            with self.subTest(mode=mode):
                replies, _ = self.exchange([frame], mode)
                self.assertEqual(replies[0][1], "ERR")

    def test_bad_crc_and_duplicate_fields_do_not_apply(self):
        good = encode_frame("b", "SET", values_payload(Config(), 37))
        bad_crc = good[:-5]+b"0000\n"
        replies, counts = self.exchange([bad_crc, encode_frame("c", "SET", values_payload(Config(), 37)+";kp=4")])
        self.assertEqual(len(replies), 1)
        self.assertEqual(replies[0][1], "ERR")
        self.assertEqual(counts, "applications=0")


if __name__ == "__main__":
    unittest.main()
