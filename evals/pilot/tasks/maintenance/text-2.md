Plants get renamed. PlantLog.rename(old, new) keeps the waterings and the plan under the new name.
An unknown old name raises KeyError, a new name that is in use raises ValueError. A name that became
free can be given to a new plant, which starts empty. report.summary shows the current names. Files
written before today must still open.
