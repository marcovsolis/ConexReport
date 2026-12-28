import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("CONEXREPORT_DATA_DIR", os.path.join(os.path.dirname(__file__), ".data"))
