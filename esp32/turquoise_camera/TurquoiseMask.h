#pragma once

#include <stddef.h>
#include <stdint.h>

struct HsvLimits {
  int hueMin;
  int hueMax;
  int saturationMin;
  int valueMin;
};

inline bool matchesHsv(int red, int green, int blue, const HsvLimits& limits) {
  const int redGreenMax = red > green ? red : green;
  const int maximum = redGreenMax > blue ? redGreenMax : blue;
  const int redGreenMin = red < green ? red : green;
  const int minimum = redGreenMin < blue ? redGreenMin : blue;
  const int chroma = maximum - minimum;

  if (chroma == 0 || maximum * 100 < limits.valueMin * 255 ||
      chroma * 100 < limits.saturationMin * maximum) {
    return false;
  }

  // Keep the hue numerator in degrees times chroma to avoid division per pixel.
  int scaledHue;
  if (maximum == red) {
    scaledHue = 60 * (green - blue);
  } else if (maximum == green) {
    scaledHue = 120 * chroma + 60 * (blue - red);
  } else {
    scaledHue = 240 * chroma + 60 * (red - green);
  }
  if (scaledHue < 0) scaledHue += 360 * chroma;
  return scaledHue >= limits.hueMin * chroma && scaledHue < (limits.hueMax + 1) * chroma;
}

inline size_t addMaskBlock(const uint8_t* rgb, size_t width, size_t height, size_t firstPixel, size_t stride,
                           const HsvLimits& limits, uint8_t* mask) {
  size_t matching = 0;
  for (size_t row = 0; row < height; ++row, firstPixel += stride) {
    for (size_t pixel = firstPixel; pixel < firstPixel + width; ++pixel, rgb += 3) {
      const unsigned hit = matchesHsv(rgb[0], rgb[1], rgb[2], limits);
      mask[pixel / 8] |= hit << (pixel % 8);
      matching += hit;
    }
  }
  return matching;
}
