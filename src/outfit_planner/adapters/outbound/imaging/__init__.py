"""Image adapters.

OpenCV refuses to decode an image of more than `MAX_DECODED_PIXELS` pixels, so a small file
that unpacks into a huge image never fills the memory. OpenCV reads the limit once, when it
loads, so it is set here, before a module of this package imports cv2.
"""

import os

MAX_DECODED_PIXELS = 64_000_000
"""Enough for a 61-megapixel camera photo; decoded, such a photo takes about 200 MB."""

os.environ["OPENCV_IO_MAX_IMAGE_PIXELS"] = str(MAX_DECODED_PIXELS)
