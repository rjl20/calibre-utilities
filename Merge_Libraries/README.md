# Calibre Library Merging
## Design notes

I have two Calibre libraries with an unknown amount of overlap. I want to merge them into one unified library so I can use the recent per-user library feature of [Calibre-Web-NextGen](https://github.com/new-usemame/Calibre-Web-NextGen) and not keep duplicate copies of everything that's in both.

When merging, there will be cases where the same book exists in both libraries in the same format, but it is not the same file. This does a little fuzzing on comparing the similarity of epub, mobi, and azw3 files:
* For purposes of comparing similarity, ignore any file ending in ".opf"
* For purposes of comparing similarity, also ignore a META-INF/calibre_bookmarks.txt file.
* Compare the file sizes and names of remaining files.
* If there are no differences, these are effectively the same file. If one of them has a bookmarks file and the other doesn't, pick the one without it. Otherwise, pick the copy in the first library.
* If there are differences, pick the version from the first library and copy the version from the second library into a Conflicts folder, mirroring the directory structure of the Merged folder.

For metadata, throw out any ratings and user_metadata information. We haven't been using those much, but some books have ratings from metadata imports, so this is a good opportunity to get rid of that. 

Generate a new calibre id for the copy of the book in the merged library, sequentially during the run.

Either pick one of the existing UUIDs or create a new one for the merged copy.

--add-subject: lets me add a tag to the merged copy. Useful for tagging which libraries the book was found in before the merge.

--tag-map: work in progress, but lets me create a CSV map of tags found in the originals to tags I want to apply to the merged library. "Cookery" to "Cooking", for example, if the libraries use different tags for the same thing. Also an opportunity to get rid of a whole lot of tags I don't care about that got added by metadata imports in calibre.

If using the above, also --unmapped-tags-out: a file containing tags found in the metadata but not in the map. Unmapped tags get passed through to the merged library unmodified, so it'd be nice to know what they were for further cleanup.

