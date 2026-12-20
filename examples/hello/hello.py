"""mesh run examples/hello/hello.py"""
import os
import platform

print(f"Hello from a {platform.machine()} container on {platform.node()}")
print(f"Python {platform.python_version()}, {os.environ.get('MESH_CPUS')} CPU(s) granted")
print("sum of squares:", sum(i * i for i in range(10_000_000)))
