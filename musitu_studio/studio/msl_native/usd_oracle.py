"""Fixed OpenUSD description script. Runs INSIDE the pinned Blender only for its bundled OpenUSD (pxr).

It reads one USD text file named after ``--``, never touches bpy data, the network or other files,
and prints one line ``USD_ORACLE=<json>``. It is evidence tooling, not part of any dispatch path.
Launch it only in the owner-authorized local sandbox with the same isolation as the worker, e.g.

    unshare --user --map-root-user --net --ipc --uts --pid --fork --mount-proc --kill-child \
      <blender> --background --factory-startup --disable-autoexec --python-exit-code 1 \
      --python usd_oracle.py -- <file.usda>
"""
import sys
sys.dont_write_bytecode = True
import hashlib
import json
from pathlib import Path


def describe(text):
    from pxr import Sdf, Usd, UsdGeom, UsdShade
    layer = Sdf.Layer.CreateAnonymous('.usda')
    out = {'schema': 'musitu.studio.usd-oracle.v1', 'usda_sha256': hashlib.sha256(text.encode()).hexdigest(),
           'imported': bool(layer.ImportFromString(text))}
    if not out['imported']:
        return out
    stage = Usd.Stage.Open(layer)
    out.update(usd_version=list(Usd.GetVersion()), up_axis=str(UsdGeom.GetStageUpAxis(stage)),
               meters_per_unit=UsdGeom.GetStageMetersPerUnit(stage), fps=stage.GetFramesPerSecond(),
               time_codes=[stage.GetStartTimeCode(), stage.GetEndTimeCode()],
               default_prim=str(stage.GetDefaultPrim().GetPath()) if stage.GetDefaultPrim() else None,
               external_references=sorted(layer.GetExternalReferences()), sublayers=list(layer.subLayerPaths),
               prototype_count=len(stage.GetPrototypes()))
    start, end = int(stage.GetStartTimeCode()), int(stage.GetEndTimeCode())
    cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default'])
    prims, shaders = [], {}
    for prim in stage.Traverse():
        item = {'path': str(prim.GetPath()), 'type': str(prim.GetTypeName()), 'instance': bool(prim.IsInstance())}
        if prim.IsA(UsdGeom.Xformable):
            matrix = UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(Usd.TimeCode.Default())
            # USD uses row vectors; report the column-vector 3x4 form (rows of the rotation/scale block plus translation).
            item['world_matrix'] = [[matrix[c][r] for c in range(3)] + [matrix[3][r]] for r in range(3)]
            item['world_translation'] = list(matrix.ExtractTranslation())
            direction = matrix.TransformDir((0, 0, -1))
            length = direction.GetLength()
            item['world_minus_z'] = [v / length for v in direction] if length else None
            if prim.GetPath().HasPrefix('/MSL/Nodes'):
                box = cache.ComputeWorldBound(prim).ComputeAlignedRange()
                if not box.IsEmpty():
                    item['world_bounds'] = [list(box.GetMin()), list(box.GetMax())]
        binding = UsdShade.MaterialBindingAPI(prim).GetDirectBinding().GetMaterialPath()
        if binding:
            item['material'] = str(binding)
        samples, evaluated = {}, {}
        for attribute in prim.GetAttributes():
            if attribute.GetNumTimeSamples():
                samples[attribute.GetName()] = [[t, list(attribute.Get(t))] for t in attribute.GetTimeSamples()]
                evaluated[attribute.GetName()] = [[t, list(attribute.Get(t))] for t in range(start, end + 1)]
        if samples:
            item['time_samples'], item['evaluated'] = samples, evaluated
        prims.append(item)
        if prim.IsA(UsdShade.Shader):
            shader = UsdShade.Shader(prim)
            shaders[item['path']] = {'id': shader.GetIdAttr().Get(),
                                     'inputs': {i.GetBaseName(): (list(i.Get()) if hasattr(i.Get(), '__len__') else i.Get()) for i in shader.GetInputs()}}
    out.update(prims=prims, shaders=shaders)
    return out


if __name__ == '__main__':
    source = Path(sys.argv[sys.argv.index('--') + 1])
    print('USD_ORACLE=' + json.dumps(describe(source.read_text()), sort_keys=True))
