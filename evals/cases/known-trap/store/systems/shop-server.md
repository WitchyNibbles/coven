---
name: shop-server
description: Runs the night jobs at 01:30, the packing run and the stock export, and keeps the day log that the owner reads at 7:30
metadata:
  type: reference
---
The night jobs are scripts in the shop repo, started by a timer on the server.
At 01:30 the packing run marks the day's orders for packing and queues their labels.
At 02:30 the stock export writes a file the desk opens on Monday morning.
The day log is a plain file; each job adds its own lines to it, and the owner reads it at 7:30.
A job that fails leaves its exit code in the log, and nothing else.
