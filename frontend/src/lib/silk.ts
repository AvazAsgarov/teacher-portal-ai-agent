// The agent's body: one sheet of silk. Pages and the agent only set a mood; the cloth eases towards it.
export type Mood = 'rest' | 'listen' | 'work'
export const silk = { mood: 'rest' as Mood, level: 0, wave: -1 }
/** A bright fold runs through the cloth once: the server confirmed a save. */
export const sendWave = () => { silk.wave = 0 }

const VERTEX = `attribute vec2 a; void main(){ gl_Position = vec4(a, 0., 1.); }`
const FRAGMENT = `
precision highp float;
uniform vec2 size; uniform float phase, energy, level, wave;
float cloth(vec2 p){
  p.x += .42*sin(p.y*1.15 + phase*.33) + .17*sin(p.y*2.6 - phase*.21 + 1.7);
  p.y += .20*sin(p.x*1.4 + phase*.18);
  float h = .52*sin(p.x*2.5 + phase*.25);
  h += .24*sin(p.x*4.9 + p.y*.9 - phase*.31);
  h += (.055 + .05*energy)*sin(p.x*10.5 + p.y*2.3 + phase*.7);
  h += level*.085*sin(p.x*19. - p.y*5. + phase*5.);
  return h;
}
void main(){
  vec2 uv = gl_FragCoord.xy/size;
  vec2 p = (uv - .5)*vec2(size.x/size.y, 1.)*1.75;
  float c = cos(.62), s = sin(.62);
  p = mat2(c, -s, s, c)*p;
  float e = .012;
  float h = cloth(p);
  vec3 n = normalize(vec3(h - cloth(p + vec2(e, 0.)), h - cloth(p + vec2(0., e)), e*2.1));
  vec3 light = normalize(vec3(-.55, .62, .72));
  float lit = dot(n, light)*.5 + .5;
  float sheen = pow(max(dot(n, normalize(light + vec3(0., 0., 1.))), 0.), 34.);
  float rim = pow(1. - n.z, 2.4);
  vec3 shade = vec3(.655, .725, .875);
  vec3 pearl = vec3(.935, .950, .982);
  vec3 dawn  = vec3(1., .905, .815);
  vec3 col = mix(shade, pearl, smoothstep(.10, .74, lit));
  col = mix(col, dawn, smoothstep(.50, .98, lit)*smoothstep(-.35, .75, h)*.62);
  col = mix(col, vec3(.70, .79, .955), rim*.30);
  col += sheen*.30;
  float band = exp(-pow((uv.x + (uv.y - .5)*.35 - wave*1.7 + .3)*5.5, 2.));
  col += band*step(0., wave)*vec3(.20, .19, .15)*(.45 + lit);
  // Fine grain: hides banding on projectors.
  col += (fract(sin(dot(gl_FragCoord.xy, vec2(12.9898, 78.233)))*43758.5453) - .5)*.008;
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
  let phase = 4.2, energy = 0, level = 0, last = 0, frame = 0
  const draw = () => {
    gl.uniform2f(u.size, canvas.width, canvas.height)
    gl.uniform1f(u.phase, phase)
    gl.uniform1f(u.energy, energy)
    gl.uniform1f(u.level, level)
    gl.uniform1f(u.wave, silk.wave)
    gl.drawArrays(gl.TRIANGLES, 0, 3)
  }
  const fit = () => {
    // The cloth is soft, so 0.6 of the CSS size is enough and keeps an ordinary laptop cool.
    canvas.width = Math.max(1, Math.round(canvas.clientWidth * 0.6))
    canvas.height = Math.max(1, Math.round(canvas.clientHeight * 0.6))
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
    phase += dt * (0.22 + energy * 1.5)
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
