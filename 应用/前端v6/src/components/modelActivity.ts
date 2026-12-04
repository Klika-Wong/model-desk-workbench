export type ActivityReading = {day:string; host:string; model:string; calls:number; measured:number; value:number|null};
export type Band = {value:number; measured:number; calls:number};

// Seed the spectrum with widely separated hues, then fill its gaps. Sort by hue on screen.
const hues = [26, 148, 255, 57, 308, 202, 94];
export function modelHue(slot:number) {
  const cycle = Math.floor(slot / hues.length);
  const depth = Math.floor(Math.log2(cycle + 1));
  const offset = (cycle + 1 - 2 ** depth) / 2 ** depth + 1 / 2 ** (depth + 1);
  return hues[slot % hues.length] + (cycle ? offset * 22 : 0);
}

export function bandColor(hue:number,value:number,max:number) {
  const intensity = Math.sqrt(Math.min(1, Math.max(0,value) / Math.max(1,max)));
  return `oklch(${(38 + 35*intensity).toFixed(2)}% ${(.07 + .085*intensity).toFixed(3)} ${hue})`;
}

export function activityByDay(readings:ActivityReading[]) {
  const days = new Map<string,Map<string,Band>>();
  let maximum = 0;
  for(const reading of readings) {
    const models = days.get(reading.day) || new Map<string,Band>();
    const model = reading.model || '未标注型号';
    const band = models.get(model) || {value:0,measured:0,calls:0};
    band.value += reading.value ?? 0;
    band.measured += reading.measured;
    band.calls += reading.calls;
    maximum = Math.max(maximum,band.value);
    models.set(model,band);
    days.set(reading.day,models);
  }
  return {days,maximum};
}
