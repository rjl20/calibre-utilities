# CW-NG User Libraries

This feature is still under development in CW-NG, so it might not be necessary for long. But right now, when you add a new user and enable "My Library" for them, you can choose to fill their library with all of the books currently in the global library, or with nothing.

There doesn't seem to be a way to "select all and add to my library" when searching in the global library yet, so right now adding books to a user library is a one-at-a-time deal. This script lets you assign books to a user's library in bulk, based on tags. 

I should probably add versions based on series and author.

NB: Neither Calibre nor Calibre-Web-NG should be active when running this, since it modifies their databases directly. app.db is from CW-NG and metadata.db is from Calibre, if you've got a Calibre desktop instance pointed at the merged library (which probably you shouldn't).