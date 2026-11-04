"""Unit tests that need no genomes and no reference data. Run them from the repository root: python3 -m unittest

Mendel reads MENDEL_DATA and MENDEL_RESOURCES once, on import, so they are pointed at empty temporary folders here,
before any test imports it: the tests never read or change a real data/ or resources/ folder.
"""
import os
import tempfile

os.environ['MENDEL_DATA'] = tempfile.mkdtemp(prefix='mendel-test-data-')
os.environ['MENDEL_RESOURCES'] = tempfile.mkdtemp(prefix='mendel-test-resources-')
for k in ('MENDEL_AI_BASE_URL', 'MENDEL_AI_API_KEY', 'ANTHROPIC_API_KEY'):
    os.environ.pop(k, None)
