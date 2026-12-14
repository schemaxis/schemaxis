# R3 coupe CFD study

R3 renders 16 views of the coupe. It varies the stored time (0.8 or 1), slice position, colouring field (velocity or pressure) and camera direction. The preview data archive contains the partitioned OpenFOAM mesh and those two field samples.

Extract `schemaxis-r3-coupe.tar.gz` beside this README. It creates `coupe/coupe.foam` and the processor directories. With ParaView installed and `SCHEMAXIS_PARAVIEW` set to its `pvpython`, run the following from this directory.

```sh
schemaxis check template.json parameters.json
schemaxis run template.json parameters.json --folder r3-run
schemaxis-viewer r3-run
```

The run publishes slice images and integral tables. To inspect an image in Studio, open the template with `schemaxis-studio template.json`, load the parameters and run the study.
