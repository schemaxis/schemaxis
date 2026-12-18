# Choosing a ParaView field in Studio

## Prototype for review

In **Add Filter → streamTracer**, select the flow input and seed source. Under **Velocity field**, choose **Mesh location** (POINTS or CELLS) and enter a **Variable name**. **Get names** inspects the flow input at its selected output port and offers numeric three-component arrays at that location. Typing a name works before any data loads. A name absent from the current inspection stays editable, since the available arrays can change between visits.

POINTS is the default for a new tracer. It gives interpolated point velocities. CELLS gives a constant velocity within each cell. The native tracer also checks for at least one three-component point array on the flow input. For cell-only data, a Cell Data to Point Data operation upstream can provide interpolated velocities.

The stored choice is the existing two-string pair, for example `["POINTS","U"]`. The operation and its dependencies remain inspectable before loading data. Asking for names is a separate, explicit upstream inspection. Changing the flow object or its output port discards the old suggestions. Whole-field expressions and existing expressions inside pairs keep their existing editing paths.

## Shared control and scope

Studio's `data-field` control serves scene colouring and the tracer. The adaptor declares the source input port, allowed associations in default order, an optional component count, and optional help for a location. Scene colouring uses the visible object and allows numeric arrays of any component count. The tracer uses its flow input and asks for three components. Each consumer continues to own the meaning of its selection.

For a wider rollout, check each native property's source port, supported associations, accepted array types and component constraints. An X/Y histogram, a glyph's orientation and scale, and a table column can each need different choices on the same dataset. Writers get their input from the export's selected node. Add support for table or other associations in the inspector where required, and use per-property declarations for the differences. Only properties with verified domains should adopt the control.

**Preference order.** A future authoring shortcut could look up a name at points first, then cells (or in reverse), show which location matched and save the explicit choice. A document that must choose again on every visit would need a runtime association policy and a rule for missing fields. That is a distinct workflow decision, particularly when both locations contain a variable named U.

## Inventory

The six curated filter pairs are `streamTracer.vectors`, `contour.field`, `threshold.field`, `warpVector.vectors`, `warpScalar.field` and `gradient.field`. Scene base colouring under `visible.<node>.field` and its per-appearance overrides already share a field control.

The table lists the **54 generated properties on 47 operation identifiers** (44 pipeline operations and three writers) whose declarations carry a native `vtkSMArrayListDomain` and a fixed pair of strings. Generated IDs can expose the same native algorithms as curated filters. The importer translates the native array-selection arguments into the authored pair. No nested proxy-choice properties matched both conditions in this catalogue.

| Generated operation | Field options | Role |
| --- | --- | --- |
| `pvAnimateModes` | `Vectors` | pipeline |
| `pvAnnotateAttributeData` | `SelectInputArray` | pipeline |
| `pvClip` | `Scalars` | pipeline |
| `pvColorByArray` | `ColorBy` | pipeline |
| `pvComputeDerivatives` | `Scalars`, `Vectors` | pipeline |
| `pvContour` | `ContourBy` | pipeline |
| `pvConvertIntoMolecule` | `AtomicNumbers` | pipeline |
| `pvCriticalTime` | `Scalars` | pipeline |
| `pvDeflectNormals` | `Vectors` | pipeline |
| `pvEvenlySpacedStreamlines2D` | `Vectors` | pipeline |
| `pvExtractComponent` | `InputArray` | pipeline |
| `pvGaussianResampling` | `ResampleField` | pipeline |
| `pvGenerateQuadraturePoints` | `QuadratureSchemeDef` | pipeline |
| `pvGlyph` | `OrientationArray`, `ScaleArray` | pipeline |
| `pvGlyphWithCustomSource` | `OrientationArray`, `ScaleArray` | pipeline |
| `pvGradient` | `ScalarArray` | pipeline |
| `pvHistogram` | `SelectInputArray` | pipeline |
| `pvHistogram2D` | `InputArrayforXAxis`, `InputArrayforYAxis` | pipeline |
| `pvImageDataToUniformGrid` | `SelectInputScalars` | pipeline |
| `pvInSituParticlePath` | `SelectInputVectors` | pipeline |
| `pvInterpolatetoQuadraturePoints` | `QuadratureSchemeDef` | pipeline |
| `pvIsoVolume` | `InputScalars` | pipeline |
| `pvLegacyParticlePath` | `SelectInputVectors` | pipeline |
| `pvLegacyStreakLine` | `SelectInputVectors` | pipeline |
| `pvLinearCellExtrusion` | `SelectInputScalars` | pipeline |
| `pvMedian` | `SelectInputScalars` | pipeline |
| `pvOctreeImagetoPointSet` | `CellArray` | pipeline |
| `pvParticlePath` | `SelectInputVectors` | pipeline |
| `pvParticleTracer` | `SelectInputVectors` | pipeline |
| `pvPointSetToOctreeImage` | `PointArray` | pipeline |
| `pvRibbon` | `Scalars`, `Vectors` | pipeline |
| `pvStreakLine` | `SelectInputVectors` | pipeline |
| `pvStreamTracer` | `Vectors` | pipeline |
| `pvStreamTracerWithCustomSource` | `Vectors` | pipeline |
| `pvSurfaceFlow` | `SelectInputVectors` | pipeline |
| `pvSurfaceVectors` | `SelectInputVectors` | pipeline |
| `pvTemporalArrayOperator` | `SelectInputArray` | pipeline |
| `pvTensorGlyph` | `Scalars`, `Tensors` | pipeline |
| `pvThreshold` | `Scalars` | pipeline |
| `pvThresholdTable` | `Column` | pipeline |
| `pvTube` | `Scalars`, `Vectors` | pipeline |
| `pvVortexCores` | `VectorField` | pipeline |
| `pvWarpByScalar` | `Scalars` | pipeline |
| `pvWarpByVector` | `Vectors` | pipeline |
| `pvWriteOpenVDBWriter` | `ColorArrayName` | writer |
| `pvWritePPLYWriter` | `ColorArrayName` | writer |
| `pvWriteTIFFWriter` | `Scalars` | writer |

The catalogue has 290 other top-level properties with that native domain and a different authored shape. They need separate review. A reader's enabled-array list selects several arrays, a measurement selects an association (including ROWS), and a sample expression combines an array with sampling coordinates. Numeric pairs, colours and extents have different meanings as well.

The inventory can be reproduced from `schemaxis.adaptors.paraview.filters.catalogue()` by selecting options with `vtkSMArrayListDomain` in `nativeDomains`, `value.minItems == value.maxItems == 2`, and `value.items.type == "string"`. The curated pairs and scene appearance fields are declared in `filters.py` and `publication.py`.
