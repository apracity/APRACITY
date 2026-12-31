import unittest
import tempfile
import shutil
import subprocess
from pathlib import Path

import numpy as np
from controllab.diagram.domain import Diagram
from controllab.diagram.engine import Engine
from controllab.diagram.codegen import export_c,generate
from controllab.diagram.examples import example


class Generated(unittest.TestCase):
    def test_no_continuous(self):
        with self.assertRaises(ValueError):generate(example(0))

    @unittest.skipUnless(shutil.which("gcc"),"GCC required")
    def test_numeric(self):
        m=Diagram(dt=.01,duration=2.)
        m.add("Step",key="r",t0=.1)
        m.add("DPID",key="pid",period=.01,limit=2.2)
        m.add("Unit",key="z")
        m.add("Scope",key="scope")
        m.connect("r","pid")
        m.connect("pid","z")
        m.connect("z","scope")
        e=Engine(m).run()
        with tempfile.TemporaryDirectory() as t:
            export_c(m,t)
            Path(t,"test.c").write_text("""#include <stdio.h>
#include "controller.h"
int main(void){
 Controller a,b;
 controller_init(&a);controller_init(&b);
 float in, out, zero=0.0f;
 for(int i=0;i<=200;i++){
  in=i>=10?1.0f:0.0f;
  controller_step(&b,&zero,&out);
  if(out!=0.0f)return 2;
  controller_step(&a,&in,&out);
  printf("%.9g\\n",out);
 }
 return 0;
}
""",encoding="ascii")
            for main in ("example","test"):
                subprocess.run(["gcc","-std=c99","-Wall","-Werror","controller.c",main+".c","-lm","-o",main+".exe"],cwd=t,check=True)
            values=subprocess.check_output([str(Path(t,"test.exe"))],cwd=t,text=True)
            np.testing.assert_allclose(np.fromstring(values,sep=" "),e.data["z",0],atol=1e-5)
