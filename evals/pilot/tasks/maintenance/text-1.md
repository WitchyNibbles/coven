Add watering plans. PlantLog.set_interval(plant, days) sets how often a plant needs water.
PlantLog.due(today) returns, sorted by name, the plants whose last watering is that many days ago or
more. A plant with an interval that was never watered is due. A plant without an interval never is.
Plans are kept in the same file, and files written before today must still open.
