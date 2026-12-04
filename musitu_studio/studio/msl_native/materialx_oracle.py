"""Fixed MaterialX validation script. Runs INSIDE the pinned Blender only for its bundled MaterialX.

It reads one JSON file named after ``--`` holding ``{"documents": {name: xml text}}``, validates each
document against the bundled standard libraries, and prints one line ``MATERIALX_ORACLE=<json>``.
No bpy data, network or other files are touched. Evidence tooling only; launch it with the same
isolation as the worker (see usd_oracle.py).
"""
import sys
sys.dont_write_bytecode = True
import hashlib
import json
from pathlib import Path


def describe(documents):
    import MaterialX as mx
    libraries = mx.createDocument()
    search = mx.getDefaultDataSearchPath()
    loaded = mx.loadLibraries(mx.getDefaultDataLibraryFolders(), search, libraries)
    out = {'schema': 'musitu.studio.materialx-oracle.v1', 'materialx_version': mx.getVersionString(),
           'library_files': len(loaded), 'open_pbr_nodedef': libraries.getNodeDef('ND_open_pbr_surface_surfaceshader') is not None,
           'documents': {}}
    for name in sorted(documents):
        text = documents[name]
        item = {'sha256': hashlib.sha256(text.encode()).hexdigest()}
        try:
            document = mx.createDocument()
            mx.readFromXmlString(document, text)
            document.importLibrary(libraries)
            valid, message = document.validate()
            item.update(valid=bool(valid), message=message[:400])
            shaders = [n for n in document.getNodes() if n.getCategory() == 'open_pbr_surface']
            materials = [n for n in document.getMaterialNodes()]
            item.update(shader_nodes=len(shaders), material_nodes=len(materials))
            if len(shaders) == 1:
                node = shaders[0]
                definition = node.getNodeDef()
                item['nodedef'] = definition.getName() if definition else None
                inputs = {}
                for value in node.getInputs():
                    declared = definition.getInput(value.getName()) if definition else None
                    inputs[value.getName()] = {'type': value.getType(), 'value': value.getValueString(),
                                               'declared_type': declared.getType() if declared else None}
                item['inputs'] = inputs
            if len(materials) == 1:
                bound = mx.getShaderNodes(materials[0])
                item['material_binds_shader'] = [n.getName() for n in bound] == [n.getName() for n in shaders]
        except Exception as error:      # a document the library cannot read is a finding, not a crash
            item.update(valid=False, message=type(error).__name__)
        out['documents'][name] = item
    return out


if __name__ == '__main__':
    source = Path(sys.argv[sys.argv.index('--') + 1])
    print('MATERIALX_ORACLE=' + json.dumps(describe(json.loads(source.read_text())['documents']), sort_keys=True))
