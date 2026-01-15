import pymodbus
print(f"PyModbus version: {pymodbus.__version__}")

# Test TCP client
from pymodbus.client import ModbusTcpClient
client = ModbusTcpClient('127.0.0.1')
print("✓ PyModbus imported successfully")

