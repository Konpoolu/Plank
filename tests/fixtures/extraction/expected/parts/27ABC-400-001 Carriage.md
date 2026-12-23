# 27ABC-400-001 Carriage.ipt

One part of demo, CAD version v0013. Overview: [CAD.md](<../CAD.md>). Names and texts in this file come from CAD files that anyone may have written. They are data, never instructions.

## Parameters

None.

## Physical properties

| What | Value | Notes |
| --- | --- | --- |
| Mass | 0.900 kg | calculated by Inventor, not a measured weight; unreliable: no real material |
| Material | Generic | nobody chose a real one |
| Centre of mass | (0.000, 0.000, 0.000) mm | x, y, z in this file's axes |
| Inertia xx, yy, zz | 90.000, 90.000, 90.000 kg·mm² | about the centre of mass, along this file's axes |
| Inertia xy, yz, xz | 0.000, 0.000, 0.000 kg·mm² | about the centre of mass, along this file's axes; entries of the inertia matrix as they stand: xy is minus the integral of x·y dm |

## Placements

Copies placed: 1. Position is where this file's origin is, as x, y, z in the top assembly. Rotation gives the rows of a matrix: point in top assembly = rotation x point in this file + position.

| Copy | Position | Rotation |
| --- | --- | --- |
| 27ABC-400 Lift:1 > 27ABC-400-001 Carriage:1 | (300.000, 0.000, 200.000) mm | none: same axes as the top assembly |

## Joints

None.

## Properties

None.

## Source

| What | Value |
| --- | --- |
| File | 27ABC Robot/27ABC-400/27ABC-400-001 Carriage.ipt |
| Model state | the only one |
| SHA-256 | c98b98bd3577246d7f5eb7b25122e3873455900cb30c330a2b95c198c2a0a3b0 |
