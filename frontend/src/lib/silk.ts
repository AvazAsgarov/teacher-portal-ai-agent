// The agent's body: one sheet of silk. Pages and the agent only set a mood; the cloth eases towards it.
export type Mood = 'rest' | 'listen' | 'work'
export const silk = { mood: 'rest' as Mood, level: 0, wave: -1 }
/** A bright fold runs through the cloth once: the server confirmed a save. */
export const sendWave = () => { silk.wave = 0 }

/** Small canvases that show a piece of the same cloth. */
export const drops = new Set<HTMLCanvasElement>()

const RESOLUTION = 0.75
const VERTEX = `attribute vec2 a; void main(){ gl_Position = vec4(a, 0., 1.); }`
const FRAGMENT = `
precision highp float;
uniform vec2 size; uniform float phase, energy, level, wave;
// One sheet, bent by slow wide waves, then pleated along its own length: broad soft ridges with finer folds beside them.
float cloth(vec2 p){
  float t = phase*.12;
  p += vec2(.55*sin(p.y*1.10 + t), .30*sin(p.x*.90 - t*.8));
  p += vec2(.24*sin(p.y*2.30 - t*1.4 + 1.3), .16*sin(p.x*2.1 + t + .6));
  float q = p.x*2.1 + p.y*.35;
  float amp = .72 + .28*sin(p.y*1.3 + p.x*.6 + t);
  float h = sin(q) + .46*amp*sin(q*2.27 + 1.1 + p.y*.5) + .21*amp*sin(q*4.9 + 2.2 - p.y*.8);
  h += (.055 + .05*energy)*sin(q*11.3 + p.y*2.1 + phase*.6);
  h += level*.07*sin(q*17. - phase*7.);
  return h*.34;
}
void main(){
  vec2 uv = gl_FragCoord.xy/size;
  vec2 p = (uv - .5)*vec2(size.x/size.y, 1.)*1.7;
  p = mat2(.77, .64, -.64, .77)*p + vec2(.6, .2);
  float e = .004;
  float h = cloth(p);
  vec2 slope = vec2(cloth(p + vec2(e, 0.)) - h, cloth(p + vec2(0., e)) - h)/e;
  vec3 n = normalize(vec3(-slope, 1.15));
  vec3 light = normalize(vec3(-.62, .50, .60));
  float lit = dot(n, light)*.5 + .5;
  float spec = dot(n, normalize(light + vec3(0., 0., 1.)));
  float gloss = pow(max(spec, 0.), 48.);
  vec3 deep  = vec3(.640, .700, .835);
  vec3 body  = vec3(.875, .902, .958);
  vec3 pearl = vec3(.985, .986, .995);
  vec3 dawn  = vec3(.995, .900, .810);
  vec3 col = mix(deep, body, smoothstep(.12, .62, lit));
  col = mix(col, pearl, smoothstep(.58, .95, lit));
  // Low places keep the warm light that bounces between folds.
  col = mix(col, dawn, smoothstep(.05, -.42, h)*smoothstep(.20, .95, lit)*.62);
  col += gloss*.12;
  float band = exp(-pow((uv.x + (uv.y - .5)*.35 - wave*1.7 + .3)*5.5, 2.));
  col += band*step(0., wave)*vec3(.24, .22, .16)*(.35 + lit);
  // Fine grain hides banding on projectors.
  col += (fract(sin(dot(gl_FragCoord.xy, vec2(12.9898, 78.233)))*43758.5453) - .5)*.004;
  gl_FragColor = vec4(min(col, 1.), 1.);
}`

/** Draws on `canvas` until the returned function is called. Without WebGL the canvas stays empty and CSS shows a still ground. */
export function drape(canvas: HTMLCanvasElement): () => void {
  const gl = canvas.getContext('webgl', { antialias: false, alpha: false, powerPreference: 'low-power' })
  if (!gl) return () => {}
  const program = gl.createProgram()
  for (const [type, source] of [[gl.VERTEX_SHADER, VERTEX], [gl.FRAGMENT_SHADER, FRAGMENT]] as const) {
    const shader = gl.createShader(type)!
    gl.shaderSource(shader, source)
    gl.compileShader(shader)
    gl.attachShader(program, shader)
  }
  gl.linkProgram(program)
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) return () => {}
  gl.useProgram(program)
  gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer())
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW)
  gl.enableVertexAttribArray(0)
  gl.bindAttribLocation(program, 0, 'a')
  gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0)
  const at = (n: string) => gl.getUniformLocation(program, n)
  const u = { size: at('size'), phase: at('phase'), energy: at('energy'), level: at('level'), wave: at('wave') }

  const still = matchMedia('(prefers-reduced-motion: reduce)')
  let phase = 70, energy = 0, level = 0, last = 0, frame = 0
  const draw = () => {
    gl.uniform2f(u.size, canvas.width, canvas.height)
    gl.uniform1f(u.phase, phase)
    gl.uniform1f(u.energy, energy)
    gl.uniform1f(u.level, level)
    gl.uniform1f(u.wave, silk.wave)
    gl.drawArrays(gl.TRIANGLES, 0, 3)
    // A drop is a lens on the brightest fold; it must be copied in the same frame as the cloth is drawn.
    const side = canvas.height * 0.8
    for (const drop of drops) drop.getContext('2d')!.drawImage(canvas, canvas.width * 0.4, canvas.height * 0.1, side, side, 0, 0, drop.width, drop.height)
  }
  const fit = () => {
    // The cloth is soft, so less than the CSS size is enough and keeps an ordinary laptop cool.
    canvas.width = Math.max(1, Math.round(canvas.clientWidth * RESOLUTION))
    canvas.height = Math.max(1, Math.round(canvas.clientHeight * RESOLUTION))
    gl.viewport(0, 0, canvas.width, canvas.height)
    draw()
  }
  const tick = (t: number) => {
    frame = requestAnimationFrame(tick)
    if (t - last < 32) return
    const dt = Math.min(0.1, (t - last) / 1000)
    last = t
    if (still.matches) { silk.wave = -1; return }
    const target = silk.mood === 'work' ? 1 : silk.mood === 'listen' ? 0.45 : 0
    energy += (target - energy) * Math.min(1, dt * 2.5)
    level += ((silk.mood === 'listen' ? silk.level : 0) - level) * Math.min(1, dt * 9)
    phase += dt * (0.35 + energy * 4)
    if (silk.wave >= 0) silk.wave = silk.wave > 1 ? -1 : silk.wave + dt / 1.5
    draw()
  }
  const wake = () => {
    cancelAnimationFrame(frame)
    if (!document.hidden) frame = requestAnimationFrame(tick)
  }
  const observer = new ResizeObserver(fit)
  observer.observe(canvas)
  document.addEventListener('visibilitychange', wake)
  fit()
  wake()
  return () => {
    cancelAnimationFrame(frame)
    observer.disconnect()
    document.removeEventListener('visibilitychange', wake)
  }
}
