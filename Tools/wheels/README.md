# PyYAML wheels for the Validate legs

`ci.yml` installs PyYAML 6.0.3 from these files with `--no-index --find-links Tools/wheels`,
so a required `Validate` check never asks an index for anything. A registry outage cannot
turn into a red merge box on a change that has nothing wrong with it.

| file | interpreter | platform |
| --- | --- | --- |
| `PyYAML-6.0.3-cp38-cp38-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl` | 3.8 | manylinux x86_64 |
| `pyyaml-6.0.3-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl` | 3.12 | manylinux x86_64 |

Both are the files the PyPI project publishes for that release, copied unchanged. The
digests are below, so a wheel swapped in a commit shows up in the diff:

```
22ba7cfcad58ef3ecddc7ed1db3409af68d023b7f940da23c6c2a1890976eda6  PyYAML-6.0.3-cp38-cp38-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl
ba1cc08a7ccde2d2ec775841541641e4548226580ab850948cbfda66a1befcdc  pyyaml-6.0.3-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl
```

The 3.8 wheel is there because `ubuntu-22.04` runs the floor leg, whose interpreter has no
newer PyYAML that installs on it; the 3.12 wheel is the release environment. Both legs are
`x86_64`, so the two manylinux tags cover them. A leg added on another interpreter or
platform fails at install, loudly, rather than falling back to an index — add the matching
wheel here when that leg is added.
