# SHA-1 collision detection

The files in `sha1dc/` are the unmodified MIT-licensed library distributed with
[Git at b8df996](https://github.com/git/git/tree/b8df996a24bc06948c56486b388fbc1434fcb18b/sha1dc).
The [upstream project](https://github.com/cr-marcstevens/sha1collisiondetection)
is by Marc Stevens and Dan Shumow. The license is in `sha1dc/LICENSE.txt`.

TachyonGit uses the library to verify incoming Git objects, so its parallel
indexer can reject a detected collision before any references are published.
