# Pellet 4.0 release notes

Invented document for evaluation.

## Changes

Pellet 4.0 stores its cache on disk instead of in memory. A restart no longer empties the cache. In our tests a cold start fell from 41 seconds to 6 seconds, while a normal read became slightly slower, from 2 to 3 milliseconds.

## Removed

The XML export has been removed. It was deprecated in version 3.2. The CSV and JSON exports are unchanged.

## Upgrading

Version 3.6 can be upgraded directly. Older versions must be upgraded to 3.6 first. Back up the settings file before you start, because the upgrade rewrites it and a downgrade is not supported.

## Known problems

On Windows, the cache folder is not deleted when the program is uninstalled. A fix is planned for 4.1.
