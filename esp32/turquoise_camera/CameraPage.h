#pragma once

const char cameraPage[] PROGMEM = R"HTML(<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Бирюзовая маска</title>
  <style>
    :root { color-scheme: dark; font-family: system-ui, sans-serif; background: #10191b; color: #e8f4f3; }
    body { max-width: 840px; margin: auto; padding: 24px 16px; }
    h1 { margin: 0 0 6px; font-size: clamp(24px, 5vw, 36px); }
    #status { min-height: 1.5em; margin: 0 0 20px; color: #8be0d2; font-variant-numeric: tabular-nums; }
    .frames, .controls { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; }
    figure { margin: 0; }
    figcaption { margin-top: 6px; color: #bed0d1; }
    canvas { display: block; width: 100%; height: auto; background: #071113; border-radius: 6px; }
    #mask { image-rendering: pixelated; }
    .controls { margin-top: 24px; padding: 16px; background: #1b2a2d; border-radius: 8px; }
    label { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 4px; }
    input { width: 100%; margin: 4px 0 0; accent-color: #57d8c6; }
    output { color: #8be0d2; font-variant-numeric: tabular-nums; }
    @media (max-width: 360px) { .controls { grid-template-columns: 1fr; } }
  </style>
</head>
<body>
  <h1>Бирюзовая маска</h1>
  <p id="status">Ждём кадр…</p>
  <div class="frames">
    <figure><canvas id="original" width="160" height="120" aria-label="Исходный кадр"></canvas><figcaption>Камера</figcaption></figure>
    <figure><canvas id="mask" width="160" height="120" aria-label="Бинарная маска"></canvas><figcaption>Маска</figcaption></figure>
  </div>
  <div class="controls">
    <label>Оттенок от <output for="hMin"></output><input type="range" id="hMin" min="0" max="359" value="155"></label>
    <label>Оттенок до <output for="hMax"></output><input type="range" id="hMax" min="0" max="359" value="200"></label>
    <label>Насыщенность от <output for="sMin"></output><input type="range" id="sMin" min="0" max="100" value="35"></label>
    <label>Яркость от <output for="vMin"></output><input type="range" id="vMin" min="0" max="100" value="25"></label>
  </div>
  <script>
    const original = document.querySelector('#original').getContext('2d');
    const mask = document.querySelector('#mask').getContext('2d');
    const status = document.querySelector('#status');
    const sliders = [...document.querySelectorAll('input[type="range"]')];
    const [hMin, hMax] = sliders;
    const decimal = new Intl.NumberFormat('ru', { maximumFractionDigits: 1 });
    let statsStarted = performance.now();
    let frameCount = 0;
    let hasImage = false;

    function showLimits() {
      for (const slider of sliders) {
        const unit = slider === hMin || slider === hMax ? '°' : '%';
        slider.previousElementSibling.value = slider.value + unit;
      }
    }

    for (const slider of sliders) {
      slider.addEventListener('input', () => {
        if (hMin.valueAsNumber > hMax.valueAsNumber) {
          const other = slider === hMin ? hMax : hMin;
          other.value = slider.value;
        }
        showLimits();
      });
    }

    function resizeCanvas(context, width, height) {
      if (context.canvas.width !== width || context.canvas.height !== height) {
        context.canvas.width = width;
        context.canvas.height = height;
      }
    }

    async function showFrame(response) {
      const width = Number(response.headers.get('X-Frame-Width'));
      const height = Number(response.headers.get('X-Frame-Height'));
      const maskWidth = Number(response.headers.get('X-Mask-Width')) || width;
      const maskHeight = Number(response.headers.get('X-Mask-Height')) || height;
      const jpegLength = Number(response.headers.get('X-JPEG-Bytes'));
      const matching = Number(response.headers.get('X-Mask-Pixels'));
      const pixels = maskWidth * maskHeight;
      const data = await response.arrayBuffer();
      if (!pixels || !jpegLength || data.byteLength !== jpegLength + Math.ceil(pixels / 8)) {
        throw new Error('Получен неполный кадр.');
      }

      const jpeg = new Uint8Array(data, 0, jpegLength);
      const bitmap = await createImageBitmap(new Blob([jpeg], { type: 'image/jpeg' }));
      resizeCanvas(original, width, height);
      original.drawImage(bitmap, 0, 0, width, height);
      bitmap.close();

      resizeCanvas(mask, maskWidth, maskHeight);
      const packed = new Uint8Array(data, jpegLength);
      const image = mask.createImageData(maskWidth, maskHeight);
      for (let pixel = 0; pixel < pixels; pixel++) {
        const value = (packed[pixel >> 3] & (1 << (pixel & 7))) ? 255 : 0;
        const offset = pixel * 4;
        image.data[offset] = value;
        image.data[offset + 1] = value;
        image.data[offset + 2] = value;
        image.data[offset + 3] = 255;
      }
      mask.putImageData(image, 0, 0);
      frameCount++;
      const now = performance.now();
      const elapsed = now - statsStarted;
      if (hasImage && elapsed < 500) return;
      let rate = '';
      if (elapsed >= 500) {
        rate = ` · ${decimal.format(1000 * frameCount / elapsed)} кадр/с`;
        frameCount = 0;
        statsStarted = now;
      }
      hasImage = true;
      const coverage = decimal.format(100 * matching / pixels);
      const message = `В маске ${coverage}% кадра (${matching} пикс.)${rate}`;
      if (status.textContent !== message) status.textContent = message;
    }

    async function update() {
      const controller = new AbortController();
      const timeout = setTimeout(() => controller.abort(), 4000);
      let success = false;
      try {
        const body = new URLSearchParams(sliders.map(slider => [slider.id, slider.value]));
        const response = await fetch('/frame', { method: 'POST', body, signal: controller.signal });
        if (response.ok) {
          await showFrame(response);
          success = true;
        } else {
          showError(await response.text());
        }
      } catch {
        showError('Кадр недоступен. Повторяем запрос…');
      } finally {
        clearTimeout(timeout);
        if (success) update();
        else setTimeout(update, 200);
      }
    }

    function showError(message) {
      frameCount = 0;
      hasImage = false;
      statsStarted = performance.now();
      for (const context of [original, mask]) {
        context.clearRect(0, 0, context.canvas.width, context.canvas.height);
      }
      if (status.textContent !== message) status.textContent = message;
    }

    showLimits();
    update();
  </script>
</body>
</html>)HTML";
