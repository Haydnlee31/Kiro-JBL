import type { OrbContact, OrbFrame } from "./orbMotion";

const untouched: OrbContact = { x: 0, y: 0, hover: 0, press: 0 };
const radius = 98.4;

// Sampling a fixed cross section keeps the diffuse skirts cheap on devices
// using software rendering. The tighter curve is the body of each light sheet.
const samplesPerUnit = 64;
const gaussian = new Float32Array(samplesPerUnit * 5);
const beam = new Float32Array(gaussian.length);
for (let i = 0; i < gaussian.length; i++) {
  const d = i / samplesPerUnit;
  gaussian[i] = Math.exp(-d * d);
  beam[i] = Math.exp(-(d ** 2.7));
}
function sample(profile: Float32Array, distance: number) {
  const index = Math.floor(Math.abs(distance) * samplesPerUnit);
  return index < profile.length ? profile[index] : 0;
}

function smooth(start: number, end: number, value: number) {
  const t = Math.max(0, Math.min(1, (value - start) / (end - start)));
  return t * t * (3 - 2 * t);
}

export function createOrbFallback(canvas: HTMLCanvasElement) {
  const display = canvas.getContext("2d");
  const field = canvas.ownerDocument.createElement("canvas");
  const context = field.getContext("2d");
  const ray = canvas.ownerDocument.createElement("canvas");
  const paint = ray.getContext("2d");
  if (!display || !context || !paint) return null;
  const ctx = context;

  // Canvas gradients are sampled in the coordinate system of the shape that
  // is filled. Reuse these in unit space for each reflection.
  function glowPaint(color: string) {
    const paint = ctx.createRadialGradient(0, 0, 0, 0, 0, 1);
    paint.addColorStop(0, color + "ff");
    paint.addColorStop(.29, color + "ab");
    paint.addColorStop(.65, color + "30");
    paint.addColorStop(1, color + "00");
    return paint;
  }

  function glow(paint: CanvasGradient, x: number, y: number, w: number, h: number,
                opacity: number, tilt = 0) {
    ctx.save();
    ctx.translate(x, y);
    ctx.rotate(tilt);
    ctx.scale(w, h);
    ctx.fillStyle = paint;
    ctx.globalAlpha = opacity;
    ctx.fillRect(-1, -1, 2, 2);
    ctx.restore();
  }

  const apricot = glowPaint("#ffc9a0");
  const rose = glowPaint("#f39bab");
  const lilac = glowPaint("#ad9cf2");
  const ivory = glowPaint("#fff7ef");
  const glass = new Path2D();
  glass.arc(0, 0, radius, 0, 2 * Math.PI);

  const pool = ctx.createLinearGradient(-94, 58, 92, 50);
  pool.addColorStop(0, "#ffc9a06e");
  pool.addColorStop(.34, "#ed85a38f");
  pool.addColorStop(.57, "#d394c875");
  pool.addColorStop(.80, "#a089eda3");
  pool.addColorStop(1, "#7462d658");

  const rim = ctx.createLinearGradient(-98, 0, 98, 0);
  rim.addColorStop(0, "#ffd1b028");
  rim.addColorStop(.30, "#ffe6d9c9");
  rim.addColorStop(.48, "#f39babaf");
  rim.addColorStop(.70, "#bbb2ffcf");
  rim.addColorStop(1, "#ad9cf220");

  // The small transparent buffer follows the ray vertically. Only the
  // luminous band needs pixel-by-pixel evaluation at phone size.
  ray.width = 192;
  ray.height = 144;
  const image = paint.createImageData(ray.width, ray.height);
  // Fade very faint light at the buffer edges, including at peak speech.
  const rowFade = Float32Array.from({ length: ray.height }, (_, row) =>
    smooth(0, 17, Math.min(row + .5, ray.height - row - .5)));

  return (f: OrbFrame, contact: OrbContact = untouched) => {
    // The shell and rim remain at display resolution. These soft light fields
    // gain little detail from extra retina pixels on a software renderer.
    const scale = Math.min(1, 352 / Math.max(1, canvas.width, canvas.height));
    const width = Math.max(1, Math.round(canvas.width * scale));
    const height = Math.max(1, Math.round(canvas.height * scale));
    if (field.width !== width) field.width = width;
    if (field.height !== height) field.height = height;
    ctx.setTransform(width / 240, 0, 0, height / 240, width / 2, height / 2);
    ctx.clearRect(-120, -120, 240, 240);
    ctx.save();
    ctx.clip(glass);

    const voice = Math.min(1, f.speaking * (.72 * f.level + .19 * f.low + .12 * f.mid + .14 * f.onset));
    const hand = .35 * contact.hover + .65 * contact.press;
    const px = contact.x * 120;
    const py = -contact.y * 120;
    const drift = Math.sin(.71 * f.time);
    const lift = 22 + 48 * voice + 2.4 * drift;
    const surface = 50 + 1.8 * Math.sin(f.time * .44);
    const lean = -13 + (4 + 4 * voice) * Math.sin(.76 * f.time + 2.2);
    const lightY = surface - lift;
    const distance = (px - lean) ** 2 + (py - lightY) ** 2;
    const pull = hand * .23 * Math.exp(-distance / 1800);
    const x = lean + (px - lean) * pull;
    const y = lightY + (py - lightY) * pull;


    // Light reflected from the foot returns to the upper glass on each side.
    glow(rose, -57, -22, 40, 65, .12, .33);
    glow(lilac, 35, -45, 64, 39, .16, -.39);

    // A shallow, tilted bowl holds the lower glass even between words.
    const tilt = 3 * drift + 3.5 * voice + 4.5 * contact.x * hand;
    const water = new Path2D();
    water.moveTo(-104, 17 + tilt);
    water.bezierCurveTo(-70, 44 + tilt, -30, surface + 4, 5, surface);
    water.bezierCurveTo(44, surface - 1, 82, 40 - tilt, 104, 23 - tilt);
    const bowl = new Path2D(water);
    bowl.lineTo(104, 105);
    bowl.lineTo(-104, 105);
    bowl.closePath();
    ctx.fillStyle = pool;
    ctx.fill(bowl);
    ctx.save();
    ctx.clip(bowl);
    glow(apricot, -36, 72, 67, 32, .65 + .11 * voice, .15);
    glow(rose, -6, 79, 70, 24, .53, -.03);
    glow(lilac, 52, 67, 57, 32, .68, -.47);
    ctx.restore();
    ctx.strokeStyle = rim;
    ctx.lineWidth = 3.2;
    ctx.globalAlpha = .22;
    ctx.stroke(water);
    ctx.lineWidth = .9;
    ctx.globalAlpha = .38;
    ctx.stroke(water);
    ctx.globalAlpha = 1;

    // The far image spreads along the inside of the glass foot.
    const foot = new Path2D();
    foot.moveTo(-86, 44);
    foot.bezierCurveTo(-70, 71, -37, 94, -7, 91);
    foot.bezierCurveTo(23, 91, 50, 79, 73, 59);
    ctx.lineWidth = 6.2;
    ctx.globalAlpha = .16;
    ctx.stroke(foot);
    ctx.lineWidth = 1.7;
    ctx.globalAlpha = .46;
    ctx.stroke(foot);
    ctx.globalAlpha = 1;

    // The tapering fold rises from the bowl to the light above it.
    const summit = y + 11.1 + 5.8 * voice;
    const fold = new Path2D();
    fold.moveTo(-89, 30 + tilt);
    fold.bezierCurveTo(-52, surface + 6, x - 9, summit + 9, x + 2, summit);
    fold.bezierCurveTo(x + 14, summit - 7, 20, surface + 12, 91, 32 - tilt);
    const veil = new Path2D(fold);
    veil.bezierCurveTo(43, surface + 25, -31, surface + 14, -89, 30 + tilt);
    veil.closePath();
    const veilTint = ctx.createLinearGradient(0, summit, 2, surface + 14);
    veilTint.addColorStop(0, "#ffdfc189");
    veilTint.addColorStop(.37, "#f39bab52");
    veilTint.addColorStop(1, "#ad9cf206");
    ctx.fillStyle = veilTint;
    ctx.fill(veil);
    ctx.strokeStyle = rim;
    ctx.lineWidth = 8;
    ctx.globalAlpha = .09;
    ctx.stroke(fold);
    ctx.lineWidth = 4.2;
    ctx.globalAlpha = .20;
    ctx.stroke(fold);
    ctx.lineWidth = 1.2;
    ctx.globalAlpha = .44;
    ctx.stroke(fold);
    ctx.globalAlpha = 1;
    const trail = surface + 15 - summit;
    glow(rose, x + 9, summit + trail * .48, 25, trail * .82, .34, -.23);
    glow(apricot, x + 7, summit + trail * .51, 11, trail * .73, .59, -.20);
    glow(ivory, x + 7, summit + trail * .57, 4.6, trail * .47, .18, -.21);
    glow(rose, -3, surface + 9, 28, 13, .49);
    glow(ivory, -7, surface + 9, 16, 3 + 2 * voice, .30 + .17 * voice, -.06);

    // Apricot and lilac sheets cross along the same vocal focus as the
    // glass shader. Their soft skirts track each bend independently.
    const open = smooth(.012, .8, voice);
    const halfLength = radius * (.66 + .30 * open);
    const focus = .23 * x + halfLength * (.055 + .22 * open)
      * Math.sin(1.22 * f.time + .58 * Math.sin(.62 * f.time))
      + 6.7 * f.onset * f.speaking * (2 * f.travel - 1);
    const slope = .083 + .037 * Math.sin(.7 * f.time);
    const pixels = image.data;
    for (let col = 0; col < ray.width; col++) {
      const u = (col + .5) * 2 / ray.width - 1;
      const dx = u - focus / halfLength;
      const belly = 1 - u * u;
      const taper = 1 - smooth(.70, 1.0, Math.abs(u));
      const twist = Math.sin(3.12 * dx) * (2.4 + 19.2 * open) * belly;
      const axis = -u * halfLength * slope - 2.7 * open * belly * Math.sin(3.3 * u - .82 * f.time);
      const width = 1 + (2.4 + 10.5 * open + 1.6 * f.onset * f.speaking) * belly;
      const warmShare = .27 + .73 * (1 - smooth(-.56, .58, dx));
      const coolShare = .29 + .71 * smooth(-.55, .47, dx);
      const central = sample(gaussian, dx / .49);
      const warmHue = .17 + .54 * smooth(-.76, .52, dx);
      const violetHue = .64 + .31 * smooth(-.24, .95, dx);
      const ridgeWidth = 1.05 + (1.1 + 2.4 * open) * central;
      for (let row = 0, i = col * 4; row < ray.height; row++, i += ray.width * 4) {
        const dy = row + .5 - ray.height / 2 - axis;
        const warmFace = (dy + twist) / width;
        const coolFace = (dy - .80 * twist) / (.82 * width);
        const warm = warmShare * sample(beam, warmFace);
        const cool = coolShare * sample(beam, coolFace);
        const warmHalo = .37 * warmShare * sample(gaussian, warmFace / 3.3);
        const coolHalo = .40 * coolShare * sample(gaussian, coolFace / 3.5);
        const w = warm + warmHalo;
        const c = cool + coolHalo;
        const light = w + c;
        const ridge = central * sample(gaussian, (dy + .11 * twist) / ridgeWidth);
        const lip = .23 * warmShare * sample(gaussian, (warmFace + .35) / .52)
          + .20 * coolShare * sample(gaussian, (coolFace - .32) / .50);
        const white = Math.min(1, central * Math.min(warm, cool) * 1.23 + .90 * ridge + lip);
        const opacity = taper * Math.min(1, 1.6 * (warm + cool) + warmHalo + coolHalo + .25 * ridge);
        pixels[i + 3] = opacity * rowFade[row] * 255;
        if (light < .001) continue;
        // Average the two spectral faces, then concentrate the overlap to cream.
        const chroma = (1 - white) / light;
        pixels[i] = chroma * ((255 - 12 * warmHue) * w + (116 + 57 * violetHue) * c) + 255 * white;
        pixels[i + 1] = chroma * ((201 - 46 * warmHue) * w + (98 + 58 * violetHue) * c) + 249 * white;
        pixels[i + 2] = chroma * ((160 + 11 * warmHue) * w + (214 + 28 * violetHue) * c) + 244 * white;
      }
    }
    paint.putImageData(image, 0, 0);
    ctx.drawImage(ray, x * .27 - halfLength, y - ray.height / 2, halfLength * 2, ray.height);

    if (hand > .005) {
      glow(px < 0 ? apricot : lilac, px, py, 16 + 9 * contact.press, 11, .39 * hand);
      glow(ivory, px - 1, py - 1, 7, 2, .73 * hand, -.44);
    }
    ctx.restore();
    // Copy clears last frame's alpha outside the current glass in one pass.
    display.globalCompositeOperation = "copy";
    display.drawImage(field, 0, 0, canvas.width, canvas.height);
  };
}
