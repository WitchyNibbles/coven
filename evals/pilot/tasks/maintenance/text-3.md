Add PlantLog.undo(). It takes back the last change of any kind: a watering, a plan or a rename.
Calling it again goes further back, also after the file was closed and opened again. With nothing
left it raises ValueError. In a file written before today, each line is one change.
