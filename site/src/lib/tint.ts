// The page's background colour, from the cover: the average of its pixels, weighted towards the colourful ones.
let last = '';

export function tintFrom(url: string): void {
  if (url === last) return;
  last = url;
  const root = document.documentElement;
  if (!url) return void root.style.removeProperty('--tint');
  const image = new Image();
  image.crossOrigin = 'anonymous';
  image.onload = () => {
    if (url !== last) return;
    const canvas = document.createElement('canvas');
    canvas.width = canvas.height = 24;
    const context = canvas.getContext('2d', { willReadFrequently: true });
    if (!context) return;
    context.drawImage(image, 0, 0, 24, 24);
    const { data } = context.getImageData(0, 0, 24, 24);
    let r = 0, g = 0, b = 0, total = 0;
    for (let i = 0; i < data.length; i += 4) {
      const [pr, pg, pb] = [data[i]!, data[i + 1]!, data[i + 2]!];
      const weight = 0.05 + (Math.max(pr, pg, pb) - Math.min(pr, pg, pb)) / 255;
      r += pr * weight; g += pg * weight; b += pb * weight; total += weight;
    }
    // A dark cover still gives its hue: the brightest channel is lifted to the same level for every cover.
    const lift = 170 / Math.max(r / total, g / total, b / total, 1);
    root.style.setProperty('--tint', [r, g, b].map((v) => Math.min(255, Math.round((v / total) * lift))).join(' '));
  };
  image.src = url;
}
