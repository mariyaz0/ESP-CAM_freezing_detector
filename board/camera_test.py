# camera_test.py - first check that the camera works.
# Grabs one greyscale 96x96 frame and prints its size and brightness.
# Run it from MicroPico (Run current file) after flashing the camera firmware.

from camera import Camera, PixelFormat, FrameSize

cam = Camera(pixel_format=PixelFormat.GRAYSCALE, frame_size=FrameSize.R96X96)

img = bytes(cam.capture())   # copy the frame out of the driver's buffer
cam.free_buffer()            # give the buffer back for the next frame

print("bytes:", len(img), "(expect 96*96 = 9216)")
print("min / max / mean:", min(img), max(img), sum(img) // len(img))
