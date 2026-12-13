import re
from calibre.customize.conversion import OutputFormatPlugin
from calibre.ptempfile import TemporaryDirectory
from calibre.utils.zipfile import ZipFile
from os import path


class CBZOutput(OutputFormatPlugin):
    name = "CBZ Output (sorted)"
    author = "Claude"
    version = (0, 0, 4)
    file_type = "cbz"
    commit_name = "cbz_output"

    def convert(self, oeb_book, output_path, input_plugin, opts, log):
        cbz = ZipFile(output_path, mode="w")

        # Collect every image item first so we can sort them all before
        # deciding on the final (renamed) order.
        images = []
        for item in oeb_book.manifest:
            if item.media_type.startswith('image'):
                basename = path.basename(item.href)
                is_cover = "cover" in path.splitext(basename)[0].lower()
                images.append((is_cover, basename, item))

        # Cover image(s) first (is_cover False < True would be wrong, so
        # sort covers to the front explicitly), then sort the rest
        # by their original filename
        images.sort(key=lambda t: (not t[0], t[1]))

        # Zero-pad the numeric prefix wide enough for the total image count.
        width = max(4, len(str(len(images))))

        with TemporaryDirectory('_img_extract_') as tdir:
            for index, (is_cover, basename, item) in enumerate(images):
                if is_cover:
                    oeb_book.logger.info("find cover image", basename)
                new_basename = f"{index:0{width}d}_{basename}"
                tmp_file = path.join(tdir, new_basename)
                with open(tmp_file, "wb") as binary_file:
                    # Write bytes to file
                    binary_file.write(item.data)
                cbz.write(tmp_file, new_basename)
