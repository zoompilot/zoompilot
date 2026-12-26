// Copyright (c) 2026-, Zeph Leggett.
//
// This file is part of zoompilot and is licensed under the MIT License.
// See the LICENSE.md file in the root directory for more details.
//
// Draws the picture that logo_ribbon.py describes. Python moves the ribbon and the stripes and owns all the
// memory, and this turns that into pixels. A 3X shows it offroad, where little else runs, so it uses every core.
//
// The work is cut into steps, and each step into pieces that whichever thread is free takes next. A step is over when
// its pieces are done, so a thread that is slow to start or to wake holds nobody up.

#include <algorithm>
#include <atomic>
#include <cmath>
#include <condition_variable>
#include <cstdint>
#include <cstring>
#include <mutex>
#include <system_error>
#include <thread>
#include <vector>
#ifdef __linux__
#include <pthread.h>
#include <sched.h>
#include <unistd.h>
#endif

namespace {

constexpr int STRIPES = 8;
constexpr int TEXEL = 10;  // floats per point of a surface: edge, nx, ny, out x, out y, seam, mirror, wrap, lip, deep
constexpr int MAX_THREADS = 8;

// the same fields in the same order as Frame in logo_ribbon.py
struct Frame {
  // sizes: the screen, the light map, a small map 1/4 of it, and the boxes around stripes that are sorted by depth
  int32_t width, height, w, h, box_w, box_h, shade_w, shade_h;
  int32_t step, nodes, rows, cols, levels, dyes, dyed;
  int32_t count[2];                    // threads in each of the two layers: loose at the light map's size, silk at half of it
  int32_t sprite_w[STRIPES], sprite_h[STRIPES];
  int32_t outline_w[STRIPES], outline_h[STRIPES], outline_at[STRIPES];
  int32_t surface_w[STRIPES], surface_h[STRIPES], surface_at[STRIPES];
  float outline_step, surface_step, unit, camera, light_max, scale, soften, strip_width;
  // where things are now
  float depth, over_stripe, clear_body, clear_core, halo;
  int32_t box_at[STRIPES][2], order[STRIPES], box_use[STRIPES];  // the last: how far from its middle a box is used, across
  float middle[STRIPES][2], turn[STRIPES][2], floats[STRIPES], tint[STRIPES][3];
  // what never changes about each stripe
  float slant[STRIPES], cell_w[STRIPES], cell_h[STRIPES], metal[STRIPES], body[STRIPES][3], core[STRIPES][3], dye[STRIPES][3];
  float windows[2][4];                 // direction, and brightness
  // the strip: nodes x 3 each, and its light along it
  const float *center, *across, *curl, *run;
  // each layer's threads: place across the strip, brightness, unevenness, pace and phase of the shimmer
  const float *u[2], *gain[2], *pace[2], *phase[2];
  float uneven[2], strength[2];
  const float *dye_along, *dye_across[2];  // dyes x nodes, dyes x threads
  const float *outline, *surface, *shade, *lit, *paint, *spots, *hues, *dither;
  const float *linear;                 // hue steps x levels x rgb
  const uint32_t *colors;
  const uint8_t *tone8;
  // near, and for maps half the size: far, the halo's two, and near. Halves, from the middle out
  const float *kernels[5];
  int32_t reach[5];
  float halo_share[2];
  // work: lines is threads x 8 x nodes: x, y, z, light, and dye
  float *lines[2], *raw[2], *raw_front[2], *raw_cut[2], *raw_dyed[2];
  float *total, *half, *front, *cut, *small_front, *small_cut, *soft_front, *soft_cut;
  float *small, *near, *far, *share, *glow, *scratch;
  uint32_t *picture;
  uint8_t *screen;                     // rgba. A row is stride bytes after the one above it, or before it
  int64_t stride;
};

inline float smoothstep(float a, float b, float x) {
  float k = std::clamp((x - a) / (b - a), 0.f, 1.f);
  return k * k * (3 - 2 * k);
}

// quick ones, good to about 1 in 1000, that the compiler can do several of at a time
inline float quick_sin(float x) {
  x *= .15915494f;                                                                // turns
  x -= std::floor(x + .5f);
  float y = x * (8 - 16 * std::fabs(x));
  return y * (.775f + .225f * std::fabs(y));
}

inline float quick_log2(float x) {
  union { float f; int32_t i; } v = {x};
  float e = (v.i >> 23) - 127;
  v.i = (v.i & 0x7fffff) | 0x3f800000;
  float m = v.f;
  return e + ((-.33582878f * m + 2) * m - 1.65871022f);
}

inline float quick_exp2(float x) {
  x = std::max(x, -126.f);
  float whole = std::floor(x), k = x - whole;
  union { int32_t i; float f; } v = {((int32_t)whole + 127) << 23};
  return v.f * (1 + k * (.6951786f + k * (.2276772f + k * .0779885f)));
}

inline float mix(float a, float b, float k) { return a + (b - a) * k; }

// a place between the points of a map 1/n the size of the screen
struct Spot {
  int at;
  float x, y;
};

inline Spot spot(float x, float y, float inv, int w, int h) {
  x = std::clamp(x * inv - .5f, 0.f, w - 1.01f);
  y = std::clamp(y * inv - .5f, 0.f, h - 1.01f);
  int col = (int)x, row = (int)y;
  return {row * w + col, x - col, y - row};
}

inline float look(const float *a, const Spot &s, int w) {
  const float *p = a + s.at, *q = p + w;
  float top = mix(p[0], p[1], s.x), low = mix(q[0], q[1], s.x);
  return mix(top, low, s.y);
}

// ***** ribbon *****

// where a layer's thread runs on its map, and at what depth. Returns the nodes where it doubles back, and its last
void place_thread(const Frame &f, int layer, int i, std::vector<int> &turns) {
  int n = f.nodes, w = f.w >> layer, h = f.h >> layer;
  float *line = f.lines[layer] + 8 * n * i, *x = line, *y = line + n, *z = line + 2 * n;
  float c = f.u[layer][i] - .5f, bend = 4 * c * c - .35f, mid_x = w / 2.f - .5f, mid_y = h / 2.f - .5f, size = h * f.camera;
  for (int j = 0; j < n; j++) {
    float px = f.center[3 * j] + f.across[3 * j] * c + f.curl[3 * j] * bend;
    float py = f.center[3 * j + 1] + f.across[3 * j + 1] * c + f.curl[3 * j + 1] * bend;
    float pz = f.center[3 * j + 2] + f.across[3 * j + 2] * c + f.curl[3 * j + 2] * bend;
    float k = size / (f.camera - pz);
    x[j] = px * k + mid_x;
    y[j] = mid_y - py * k;
    z[j] = pz;
  }
  turns.clear();
  for (int j = 1; j < n - 1; j++) {
    if ((x[j + 1] >= x[j]) != (x[j] >= x[j - 1])) turns.push_back(j);
  }
  turns.push_back(n - 1);
}

// how bright it is along its length, and the paint it carries
void light_thread(const Frame &f, int layer, int i) {
  int n = f.nodes, count = f.count[layer], h = f.h >> layer, step = 1 << layer;
  float *line = f.lines[layer] + 8 * n * i, *x = line, *y = line + n, *z = line + 2 * n, *light = line + 3 * n;
  int a = std::max(i - 1, 0), b = std::min(i + 1, count - 1);
  const float *xa = f.lines[layer] + 8 * n * a, *xb = f.lines[layer] + 8 * n * b, *ya = xa + n, *yb = xb + n;
  float per_u = (float)count / (b - a), size = f.strength[layer] * h, uneven = f.uneven[layer], gain = f.gain[layer][i];
  float pace = f.pace[layer][i], phase = f.phase[layer][i];
  float most = std::log2(6.5f), room = f.strip_width * h, inv_n = 1.f / (n - 1), per_step = 1.f / step;
  auto at_node = [&](int j, int p, int q, float per) {
    float dx = (x[q] - x[p]) * per, dy = (y[q] - y[p]) * per;
    float apart = std::max(std::fabs((xb[j] - xa[j]) * dy - (yb[j] - ya[j]) * dx) * per_u / std::sqrt(dx * dx + dy * dy + 1e-12f), 1e-3f);
    float shimmer = .65f + .35f * uneven * quick_sin(pace * j * inv_n + phase);
    // packed threads fill the gaps between them, and shine a little more than their sum
    float fills = quick_exp2(.12f * std::min(quick_log2(room / apart), most));
    light[j] = gain * shimmer * f.run[j] * (.75f + .35f * z[j]) * size * fills * (1 + .55f * uneven * smoothstep(.35f, .95f, count * per_step / apart));
  };
  at_node(0, 0, 1, 1);
  for (int j = 1; j < n - 1; j++) at_node(j, j - 1, j + 1, .5f);
  at_node(n - 1, n - 2, n - 1, 1);
  if (f.dyed) {
    float *amount = line + 4 * n;
    std::memset(amount, 0, 4 * n * sizeof(float));
    for (int s = 0; s < f.dyes; s++) {
      float share = f.dye_across[layer][s * count + i];
      if (share < 1e-4f) continue;
      const float *along = f.dye_along + s * n, *color = f.dye[s];
      for (int j = 0; j < n; j++) amount[j] += share * along[j];
      for (int c = 0; c < 3; c++) {
        float *out = amount + (c + 1) * n, k = share * color[c];
        for (int j = 0; j < n; j++) out[j] += k * along[j];
      }
    }
    for (int c = 1; c < 4; c++) {
      float *out = amount + c * n;
      for (int j = 0; j < n; j++) out[j] *= 1.3f * .88f * std::min(amount[j], 1.f) / std::max(amount[j], 1e-4f);
    }
    for (int j = 0; j < n; j++) amount[j] = .88f * std::min(amount[j], 1.f);
  }
}

// adds up a layer's light in columns from..to of its map
void add_threads(const Frame &f, int layer, int from, int to, const std::vector<int> *turns) {
  int n = f.nodes, w = f.w >> layer, h = f.h >> layer, tall = f.box_h >> layer, wide = f.box_w >> layer;
  int block = 4 >> layer, small_w = f.w / 4;
  float *total = f.raw[layer], *dyed = f.raw_dyed[layer], per_block = 1.f / (block * block);
  for (int r = 0; r < h; r++) std::memset(total + r * w + from, 0, (to - from) * sizeof(float));
  int left[STRIPES], up[STRIPES], here[STRIPES], boxes_here = 0;                  // the boxes that reach into these columns
  for (int s = 0; s < STRIPES; s++) {
    left[s] = f.box_at[s][0] >> layer;
    up[s] = f.box_at[s][1] >> layer;
    int use = f.box_use[s] >> layer, a = std::clamp(from - left[s], wide / 2 - use, wide / 2 + use), b = std::clamp(to - left[s], wide / 2 - use, wide / 2 + use);
    if (b <= a) continue;
    here[boxes_here++] = s;
    for (float *map : {f.raw_front[layer], f.raw_cut[layer]}) {
      for (int r = 0; r < tall; r++) std::memset(map + (s * tall + r) * wide + a, 0, (b - a) * sizeof(float));
    }
  }
  if (f.dyed) {
    for (int r = 0; r < 5 * (f.h / 4); r++) std::memset(dyed + r * small_w + from / block, 0, (to - from) / block * sizeof(float));
  }

  for (int i = 0; i < f.count[layer]; i++) {
    const float *line = f.lines[layer] + 8 * n * i, *x = line, *y = line + n, *z = line + 2 * n, *light = line + 3 * n, *dye = line + 4 * n;
    // Walk the thread a column at a time. It doubles back where the strip turns away
    int a = 0;
    for (int b : turns[i]) {
      bool right = x[a + 1] >= x[a];
      int j = right ? a : b, dir = right ? 1 : -1, last = right ? b : a;
      int first = std::max(0, (int)std::ceil(x[j])), end = std::min(w, (int)std::floor(x[last]) + 1);  // of the whole run
      int lo = std::max(from, first), hi = std::min(to, end);
      int a0 = a;
      a = b;
      if (hi <= lo) continue;

      for (int skip = 64 * dir; skip; skip /= 2) {                                 // on to the first column
        while ((last - j - skip) * dir > 0 && x[j + skip] < lo - 1) j += skip;
      }
      int known = -1;
      float per_gap = 0;
      auto height = [&](int col, int &at, float &part) {
        while (at + dir != last && x[at + dir] < col) at += dir;
        if (at != known) {
          float gap = x[at + dir] - x[at];
          per_gap = gap > 1e-6f ? 1 / gap : 0;
          known = at;
        }
        part = std::clamp((col - x[at]) * per_gap, 0.f, 1.f);
        return mix(y[at], y[at + dir], part);
      };
      float part, next_part = 0, row, next = height(lo, j, next_part), before = next;
      if (lo > first) {
        int k = j, begin = right ? a0 : b;
        while (k != begin && x[k] > lo - 1) k -= dir;
        before = height(lo - 1, k, part);
      }
      int next_at = j;
      for (int col = lo; col < hi; col++) {
        int at = next_at, to_node = at + dir;
        row = next;
        part = next_part;
        bool more = col + 1 < end;
        if (more) next = height(col + 1, next_at, next_part);
        float rise = more ? next - row : row - before;
        before = row;
        float amount = mix(light[at], light[to_node], part) * std::sqrt(1 + rise * rise), depth = mix(z[at], z[to_node], part) - f.depth;

        // it covers the rows up to its neighbors' halfway points, in finer steps where the thread is steep
        int parts = std::clamp((int)std::ceil(std::fabs(rise)), 1, 40);
        float per_part = 1;
        if (parts > 1) {
          per_part = 1.f / parts;
          amount *= per_part;
        }
        float front[STRIPES], cut[STRIPES];
        int in[STRIPES], boxes = 0;
        float highest = row - std::fabs(rise), lowest = row + std::fabs(rise) + 1;
        for (int k = 0; k < boxes_here; k++) {
          int s = here[k], use = f.box_use[s] >> layer, across = col - left[s] - wide / 2;
          float away = depth - f.floats[s];
          if (away < -.055f || across < -use || across >= use || lowest < up[s] || highest > up[s] + tall) continue;
          in[boxes] = s;
          front[boxes] = amount * smoothstep(-.03f, .03f, away);
          cut[boxes++] = std::fabs(away) < .055f ? amount * quick_exp2(away * away * -5635.5f) : 0;
        }
        float carried[4];
        if (f.dyed) for (int c = 0; c < 4; c++) carried[c] = mix(dye[c * n + at], dye[c * n + to_node], part) * amount * per_block;

        for (int p = 0; p < parts; p++) {
          float at_row = row + rise * ((p + .5f) * per_part - .5f);
          if (at_row <= -1 || at_row >= h) continue;
          int top = (int)(at_row + 1) - 1;
          float low = at_row - top, high = 1 - low;
          float *at_spot = total + top * w + col;
          if (top >= 0) at_spot[0] += amount * high;
          if (top < h - 1) at_spot[w] += amount * low;
          for (int k = 0; k < boxes; k++) {
            int s = in[k], r = top - up[s];
            if (r < 0 || r >= tall - 1) continue;
            int spot_at = (s * tall + r) * wide + col - left[s];
            float *box = f.raw_front[layer] + spot_at;
            box[0] += front[k] * high;
            box[wide] += front[k] * low;
            if (cut[k] > 0) {
              box = f.raw_cut[layer] + spot_at;
              box[0] += cut[k] * high;
              box[wide] += cut[k] * low;
            }
          }
          if (f.dyed) {
            float *d = dyed + (std::max(top, 0) / block) * small_w + col / block;
            int size = small_w * (f.h / 4);
            d[0] += amount * per_block;
            for (int c = 0; c < 4; c++) d[(c + 1) * size] += carried[c];
          }
        }
      }
    }
  }
}

// one row of a map where each value gives k of itself to the one on either side, down and then across
void soften_row(const float *a, int w, int stride, int h, int r, float k, float *out, float *row) {
  const float *mid = a + r * stride, *above = r > 0 ? mid - stride : mid, *below = r < h - 1 ? mid + stride : mid;
  float share_above = r > 0 ? k : 0, share_below = r < h - 1 ? k : 0, keep = 1 - 2 * k;
  for (int x = 0; x < w; x++) row[x] = mid[x] * keep + above[x] * share_above + below[x] * share_below;
  out[0] = row[0] * keep + row[1] * k;
  for (int x = 1; x < w - 1; x++) out[x] = row[x] * keep + (row[x - 1] + row[x + 1]) * k;
  out[w - 1] = row[w - 1] * keep + row[w - 2] * k;
}

// one row of a map n times larger, evenly graded between the values
void grow_row(const float *a, int w, int h, int n, int r, float *out, float *row) {
  float at = (r + .5f) / n - .5f;
  int top = (int)std::floor(at);
  float k = at - top;
  const float *p = a + std::clamp(top, 0, h - 1) * w, *q = a + std::clamp(top + 1, 0, h - 1) * w;
  for (int x = 0; x < w; x++) row[x + 1] = mix(p[x], q[x], k);
  row[0] = row[1];
  row[w + 1] = row[w];
  const float *at_mid = row + 1, *before = row, *after = row + 2;
  if (n == 4) {
    for (int x = 0; x < w; x++) {
      float mid = at_mid[x], to_left = before[x] - mid, to_right = after[x] - mid;
      out[4 * x] = mid + .375f * to_left;
      out[4 * x + 1] = mid + .125f * to_left;
      out[4 * x + 2] = mid + .125f * to_right;
      out[4 * x + 3] = mid + .375f * to_right;
    }
    return;
  }
  for (int i = 0; i < n; i++) {
    float side_at = (i + .5f) / n - .5f, t = std::fabs(side_at);
    const float *side = side_at > 0 ? after : before;
    for (int x = 0; x < w; x++) out[x * n + i] = at_mid[x] * (1 - t) + side[x] * t;
  }
}

// a map's loose and silk layers together
void join_row(const float *loose, const float *silk, int w, int stride, int h, int r, float k, float *out, float *work) {
  // silk is softened by the rows it needs
  int sw = w / 2, sh = h / 2;
  float *a = work, *b = work + w + 8, *row = b + w + 8, *half = row + w + 8, at = (r + .5f) / 2 - .5f;
  int top = (int)std::floor(at);
  float share = at - top;
  soften_row(silk, sw, stride / 2, sh, std::clamp(top, 0, sh - 1), .25f, a, row);
  soften_row(silk, sw, stride / 2, sh, std::clamp(top + 1, 0, sh - 1), .25f, b, row);
  for (int x = 0; x < sw; x++) half[x + 1] = mix(a[x], b[x], share);
  half[0] = half[1];
  half[sw + 1] = half[sw];
  soften_row(loose, w, stride, h, r, k, out, row);
  for (int x = 0; x < sw; x++) {
    out[2 * x] += .75f * half[x + 1] + .25f * half[x];
    out[2 * x + 1] += .75f * half[x + 1] + .25f * half[x + 2];
  }
}

void shrink(const float *a, float *out, int w, int n, int from, int to) {
  float per = 1.f / (n * n);
  for (int r = from; r < to; r++) {
    float *o = out + r * (w / n);
    std::memset(o, 0, w / n * sizeof(float));
    for (int k = 0; k < n; k++) {
      const float *p = a + (r * n + k) * w;
      for (int x = 0; x < w / n; x++) for (int i = 0; i < n; i++) o[x] += p[x * n + i] * per;
    }
  }
}

// a soft blur. Light past the edge is lost
void blur(const float *a, float *out, int w, int h, const float *kernel, int reach, float gain, bool add, float *work) {
  for (int r = 0; r < h; r++) {
    float *row = work + r * w;
    const float *mid = a + r * w;
    for (int x = 0; x < w; x++) row[x] = kernel[0] * mid[x];
    for (int k = 1; k <= reach; k++) {
      bool above = r >= k, below = r + k < h;
      if (!above && !below) break;
      const float *p = above ? mid - k * w : mid + k * w, *q = below ? mid + k * w : p;
      float share = kernel[k], other = above && below ? share : 0;
      for (int x = 0; x < w; x++) row[x] += share * p[x] + other * q[x];
    }
  }
  std::vector<float> line(w + 2 * reach);                                         // with nothing on either side
  for (int r = 0; r < h; r++) {
    float *to = out + r * w, *mid = line.data() + reach, first = gain * kernel[0];
    std::memcpy(mid, work + r * w, w * sizeof(float));
    if (!add) std::memset(to, 0, w * sizeof(float));
    for (int x = 0; x < w; x++) to[x] += first * mid[x];
    int k = 1;
    for (; k + 1 <= reach; k += 2) {
      float share = gain * kernel[k], next = gain * kernel[k + 1];
      for (int x = 0; x < w; x++) to[x] += share * (mid[x - k] + mid[x + k]) + next * (mid[x - k - 1] + mid[x + k + 1]);
    }
    if (k <= reach) for (int x = 0; x < w; x++) to[x] += gain * kernel[k] * (mid[x - k] + mid[x + k]);
  }
}

// the sum of two blurs so wide that half the map's size will do. Their kernels are given for that size
void blur_wide(const Frame &f, const float *a, float *out, int w, int h, int k, float gain, int k2, float gain2, bool add, float *work) {
  int hw = w / 2, hh = h / 2;
  float *half = work + w * h, *sum = half + hw * hh, *row = sum + hw * hh, *line = row + w + 8;
  shrink(a, half, w, 2, 0, hh);
  blur(half, sum, hw, hh, f.kernels[k], f.reach[k], gain, false, work);
  if (gain2 > 0) blur(half, sum, hw, hh, f.kernels[k2], f.reach[k2], gain2, true, work);
  for (int r = 0; r < h; r++) {
    float *to = out + r * w;
    grow_row(sum, hw, hh, 2, r, line, row);
    if (add) for (int x = 0; x < w; x++) to[x] += line[x];
    else std::memcpy(to, line, w * sizeof(float));
  }
}

inline float tone(float light) {
  return std::clamp((std::pow(1 - std::exp(-1.25f * light), 1 / 1.55f) - .012f) * 1.012f, 0.f, 1.f);
}

// ***** the picture behind the stripes *****

void color_row(const Frame &f, int r, float *work) {
  int w = f.w, sw = w / 4, sh = f.h / 4;
  float *light = work, *row = light + w, *mine = row + w, *paint = mine + w, *glow = paint + 3 * w, *sum = glow + w;
  grow_row(f.small, sw, sh, 4, r, light, row);
  const float *total = f.total + r * w;
  for (int x = 0; x < w; x++) light[x] += total[x];

  // each stripe's shadow falls on what is behind it, and not on what is in front
  for (int s = 0; s < STRIPES; s++) {
    // it moves smoothly, though the box only moves by four points at a time
    float mid_x = f.middle[s][0] / f.step, mid_y = f.middle[s][1] / f.step, down = r - mid_y + f.shade_h;
    int cx = (int)std::floor(mid_x), at = (int)std::floor(down);
    if (at < 0 || at >= 2 * f.shade_h - 1) continue;
    float part_x = mid_x - cx, part_y = down - at, a = (1 - part_y) * (1 - part_x), b = (1 - part_y) * part_x, c = part_y * (1 - part_x), d = part_y * part_x;
    const float *shade = f.shade + (s * 2 * f.shade_h + at) * 2 * f.shade_w - (cx - f.shade_w), *below = shade + 2 * f.shade_w;
    const float *front = f.front + (s * f.box_h + r - f.box_at[s][1]) * f.box_w - f.box_at[s][0];
    int use = std::min(f.shade_w, f.box_use[s]) - 4;                               // it may be that far from the box's middle
    for (int x = std::max(cx - use, 0); x < std::min(cx + use, w); x++) {
      float dark = a * shade[x] + b * shade[x - 1] + c * below[x] + d * below[x - 1];
      light[x] *= 1 - dark * (1 - std::min(front[x] / std::max(total[x], 1e-3f), 1.f));
    }
  }

  const float *dither = f.dither + r * w, *other = f.dither + (f.h - 1 - r) * w;
  uint32_t *out = f.picture + r * w;
  int top = f.levels - 1;
  int from = w, to = 0;                                                           // where the light has taken on paint
  if (f.dyed) {
    grow_row(f.share, sw, sh, 4, r, mine, row);
    for (from = 0; from < w && mine[from] < .004f;) from++;
    for (to = w; to > from && mine[to - 1] < .004f;) to--;
    if (to > from) for (int c = 0; c < 3; c++) grow_row(f.share + (c + 1) * sw * sh, sw, sh, 4, r, paint + c * w, row);
  }
  // the light's level at each spot, in steps that blend into each other
  int32_t *levels = (int32_t *)sum, *dyes = levels + w;
  for (int x = 0; x < w; x++) levels[x] = std::min((int)(std::sqrt(light[x]) * f.scale + dither[x]), top);
  if (f.hues[0] > 0 || f.hues[w - 1] > 0) {
    for (int x = 0; x < w; x++) levels[x] += (int)(f.hues[x] + other[x] * .999f) * f.levels;
  }
  for (int x = 0; x < w; x++) out[x] = f.colors[levels[x]];
  if (to > from) {
    float *hot = row;
    for (int x = from; x < to; x++) hot[x] = .6f * smoothstep(.35f, 3.2f, light[x]);
    for (int x = from; x < to; x++) out[x] = 0xff000000u;
    for (int c = 0; c < 3; c++) {
      const float *plain = f.linear + c, *color = paint + c * w;
      float *v = (float *)dyes;
      for (int x = from; x < to; x++) v[x] = plain[3 * levels[x]];
      for (int x = from; x < to; x++) {
        float own = std::min(mine[x], 1.f), all = v[x] * (1 - own) + light[x] * (color[x] * (1 - hot[x]) + mine[x] * hot[x]);
        v[x] = std::min(std::sqrt(std::max(all, 0.f)) * f.scale + dither[x], (float)top);
      }
      for (int x = from; x < to; x++) out[x] |= (uint32_t)f.tone8[(int)v[x]] << (8 * c);
    }
  }

  // the glow around lit stripes
  int a = std::max(r / 4 - 1, 0) * sw, b = std::min(r / 4 + 2, sh) * sw;
  auto shows = [](float v) { return v > 1e-3f; };
  for (int c = 0; c < 3; c++) {
    const float *map = f.glow + c * sw * sh;
    if (!std::any_of(map + a, map + b, shows)) continue;
    grow_row(map, sw, sh, 4, r, glow, row);
    for (int x = 0; x < w; x++) {
      float v = (out[x] >> (8 * c)) & 255;
      uint32_t lit = (int32_t)(v + (255 - v) * glow[x] + other[x] * .999f);
      out[x] = (out[x] & ~(255u << (8 * c))) | lit << (8 * c);
    }
  }
}

// ***** stripes *****

// where a point of a stripe's sprite lands on its face, which is turned and seen in perspective
struct Face {
  float inv_x, inv_y, sin_x, sin_y, slant;
  Face(const Frame &f, int s) : inv_x(1 / std::cos(f.turn[s][0])), inv_y(1 / std::cos(f.turn[s][1])), sin_x(std::sin(f.turn[s][0]) / 420),
                                sin_y(std::sin(f.turn[s][1]) / 420), slant(f.slant[s]) {}
  void operator()(float px, float py, float &x, float &y) const {
    px *= inv_x;
    py *= inv_y;
    float seen = std::clamp(1 + px * sin_x + py * sin_y, .8f, 1.25f);
    y = py * seen;
    x = px * seen + y * slant;
  }
};

// the screen pixel a stripe's sprite begins at. It lies on whole pixels, and its points are where those are, so that it moves smoothly
inline int begins(float middle, int size) { return (int)std::ceil(middle - size / 2.f - .5f); }

// and how far that is from where it should. A face shaded at fewer points than there are pixels is shaded at the same spots
// of the stripe however it moves, and laid down this much off: its rim is so thin that other spots would look different
inline float off(float middle, int size) { return begins(middle, size) - (middle - size / 2.f); }

// a row of a stripe's face: a glossy black dome that mirrors the ribbon, lit from within by its own paint
void paint_row(const Frame &f, int s, int r, uint32_t *out) {
  int step = f.step, w = f.sprite_w[s] / step, table_w = f.surface_w[s], table_h = f.surface_h[s], q = 4 * step;
  int sw = f.w / 4, sh = f.h / 4, hw = f.w / 2, hh = f.h / 2, bw = f.box_w / 4, bh = f.box_h / 4;
  const Face face(f, s);
  const float unit = f.unit, inv_table = 1 / f.surface_step, *table = f.surface + (size_t)f.surface_at[s] * TEXEL;
  const float *front_map = f.front + s * f.box_w * f.box_h, *cut_map = f.cut + s * f.box_w * f.box_h;
  const float *soft_front = f.soft_front + s * bw * bh, *soft_cut = f.soft_cut + s * bw * bh;
  const float *lit_map = f.lit + s * f.rows * f.cols, *paint_map = f.paint + s * f.rows * f.cols;
  const float inv_q = 1.f / q, inv_step = 1.f / step, mid_x = f.middle[s][0], mid_y = f.middle[s][1];
  const float left = f.box_at[s][0] * step, up = f.box_at[s][1] * step;
  const float off_x = (step > 1 ? 0 : off(mid_x, f.sprite_w[s])) - f.sprite_w[s] / 2.f;
  const float hy = (r + .5f) * step + (step > 1 ? 0 : off(mid_y, f.sprite_h[s])) - f.sprite_h[s] / 2.f;

  for (int c = 0; c < w; c++) {
    float hx = (c + .5f) * step + off_x, qx, qy, t[TEXEL];
    face(hx / unit, hy / unit, qx, qy);
    float tx = std::clamp(qx * inv_table + table_w * .5f - .5f, 0.f, table_w - 1.01f);
    float ty = std::clamp(qy * inv_table + table_h * .5f - .5f, 0.f, table_h - 1.01f);
    int col = (int)tx, row = (int)ty;
    const float *a = table + ((size_t)row * table_w + col) * TEXEL, *b = a + table_w * TEXEL;
    out[c] = 0xff000000u;
    if (a[0] * unit > 1.6f * step) continue;                                      // past its edge, and the rim that blends with it
    tx -= col;
    ty -= row;
    for (int i = 0; i < TEXEL; i++) t[i] = mix(mix(a[i], a[i + TEXEL], tx), mix(b[i], b[i + TEXEL], tx), ty);
    float seam = t[5], mirror = t[6], wrap = t[7], lip = t[8], deep = t[9];
    float nx = t[1] - 1.1f * f.turn[s][0], ny = t[2] - 1.1f * f.turn[s][1];       // y down
    float x = mid_x + hx, y = mid_y + hy;
    Spot here = spot(x, y, inv_q, sw, sh);

    // the ribbon's color here, with any paint it carries
    float tint[3] = {f.tint[s][0], f.tint[s][1], f.tint[s][2]};
    if (f.dyed) {
      float mine = 1 - std::min(look(f.share, here, sw), 1.f);
      for (int i = 0; i < 3; i++) tint[i] = tint[i] * mine + look(f.share + (i + 1) * sw * sh, here, sw);
    }
    // what it has soaked up here, and the paint left on it
    Spot cell = spot(qx / f.cell_w[s] + f.cols * .5f, qy / f.cell_h[s] + f.rows * .5f, 1, f.cols, f.rows);
    float lit = look(lit_map, cell, f.cols), paint = look(paint_map, cell, f.cols);
    float metal = f.metal[s] * std::min(1.3f * lit, 1.f);                         // only as far as the ribbon has reached it
    float body[3], core[3], body_max = 0, core_max = 0;
    for (int i = 0; i < 3; i++) {
      body[i] = f.body[s][i] * paint + tint[i] * f.clear_body * (1 - paint);
      core[i] = f.core[s][i] * paint + tint[i] * f.clear_core * (1 - paint);
      body_max = std::max(body_max, body[i]);
      core_max = std::max(core_max, core[i]);
    }

    // what the dome faces: a mirror image of the ribbon, stretched far to the side at the shoulders
    float mx = x + nx * 125 * unit, my = mid_y - .75f * hy + ny * 125 * unit;
    float sharp = look(f.near, spot(mx, my, inv_q, sw, sh), sw) + .95f * look(f.half, spot(mx, my, .5f * inv_step, hw, hh), hw);
    float wide = look(f.far, spot(x + nx * 210 * unit, y + ny * 210 * unit, inv_q, sw, sh), sw) * 2.7f + look(f.far, here, sw) * 1.1f;
    float behind = 1.5f * wrap * look(f.near, spot(x + t[3] * 9 * unit, y + t[4] * 9 * unit, inv_q, sw, sh), sw);

    // a soft window high on the left, wrapped around the shoulder, and a faint one opposite
    float inv = 1 / std::sqrt(nx * nx + ny * ny + 1);
    float g0 = std::max((nx * f.windows[0][0] - ny * f.windows[0][1] + f.windows[0][2]) * inv, 0.f);
    float g1 = std::max((nx * f.windows[1][0] - ny * f.windows[1][1] + f.windows[1][2]) * inv, 0.f);
    float g2 = g0 * g0, g4 = g2 * g2, g8 = g4 * g4, g16 = g8 * g8, o2 = g1 * g1, o4 = o2 * o2, o8 = o4 * o4;
    float gloss = g16 * g16 * g2 * f.windows[0][3] + o8 * o8 * o4 * f.windows[1][3];

    // The part of the ribbon nearer than the stripe hides it, but glows in its color while it is lit, and burns where it cuts through
    Spot near_by = spot(x - left, y - up, inv_step, f.box_w, f.box_h), coarse = spot(x - left, y - up, inv_q, bw, bh);
    float front = look(front_map, near_by, f.box_w), soft = look(soft_front, coarse, bw);
    float cut = look(cut_map, near_by, f.box_w), burn = look(soft_cut, coarse, bw);
    float hides = 1 - .80f * smoothstep(.02f, .30f, .8f * soft + .5f * front), hot = smoothstep(.5f, 3, front);
    float taken = f.over_stripe * std::min(1.6f * lit, 1.f) * paint;

    // an unlit stripe rests at a share of its own brightness, and the dark paints no lower than the rest, so the Z always reads
    float rest = std::max(.045f, .032f / std::max(body_max, 1e-6f));
    static const float WARM[3] = {1, .97f, .93f}, HOT[3] = {1, .93f, .88f}, SPARK[3] = {.55f, .52f, .50f};
    float inner = std::min((.45f + .75f * deep) * lit, 1.2f), fall = .42f + .74f * deep;
    // metal takes on the ribbon's color
    float pure_max = 1e-9f;
    for (int i = 0; i < 3; i++) {
      body[i] = body[i] * (1 - metal) + tint[i] * 1.25f * body_max * metal;
      core[i] = core[i] * (1 - metal) + tint[i] * 1.25f * core_max * metal;
      pure_max = std::max(pure_max, core[i]);
    }
    for (int i = 0; i < 3; i++) {
      float color = tint[i] * (wide * (body[i] * .55f + .035f) + sharp * mirror) + body[i] * rest;
      color += tint[i] * (.45f + .55f * core[i] / pure_max) * behind;
      float glow = (body[i] * .62f + (core[i] - body[i] * .62f) * inner) * fall + core[i] * lip;
      color += glow * 1.35f * lit + gloss * WARM[i] * (lit * lit * (.42f + .30f * core[i]) + .02f);
      color *= seam * hides;
      float over = tint[i] * (1 - taken) + f.dye[s][i] * taken;
      color += (over * (1 - hot) + HOT[i] * hot) * front + over * .55f * soft;
      color += (.63f * core[i] + SPARK[i]) * 1.6f * cut + core[i] * 2.2f * burn;
      out[c] |= (uint32_t)f.tone8[(int)std::min(std::sqrt(std::max(color, 0.f)) * f.scale, (float)(f.levels - 1))] << (8 * i);
    }
  }
}

// how much of a screen pixel a stripe covers, 0 to 255
inline int cover(const Frame &f, int s, const Face &face, float px, float py, float inv) {
  float x, y;
  int w = f.outline_w[s], h = f.outline_h[s];
  face(px, py, x, y);
  Spot at = spot(x * inv + w * .5f, y * inv + h * .5f, 1, w, h);
  return (int)(std::clamp(.5f - look(f.outline + f.outline_at[s], at, w) * f.unit * (1 / 1.6f), 0.f, 1.f) * 255 + .5f);
}

// bytes k / 256 of the way from p to q
inline void mix_bytes(const uint8_t *__restrict p, const uint8_t *__restrict q, int k, int count, uint8_t *__restrict out) {
  for (int x = 0; x < count; x++) out[x] = (uint16_t)(p[x] * (uint16_t)(256 - k) + q[x] * (uint16_t)k + 128) >> 8;
}

// a row of the screen out of a picture 1/n its size, w points wide and with room for one more on either side.
// The screen's pixels are off_x and off_y, half of one at most, right of and below where they would be
void grow_pixels(const uint32_t *map, int w, int h, int n, int r, uint32_t *__restrict out, uint32_t *work, float off_x = 0, float off_y = 0) {
  if (n == 1) {
    std::memcpy(out, map + r * w, w * 4);
    return;
  }
  float at = (r + .5f + off_y) / n - .5f;
  int above = (int)std::floor(at), k = (int)((at - above) * 256 + .5f);
  const uint32_t *p = map + std::clamp(above, 0, h - 1) * w, *q = map + std::clamp(above + 1, 0, h - 1) * w;
  uint32_t *row = work + 1, *side = row + w + 1;
  if (k == 0) std::memcpy(row, p, w * 4);
  else mix_bytes((const uint8_t *)p, (const uint8_t *)q, k, w * 4, (uint8_t *)row);
  row[-1] = row[0];
  row[w] = row[w - 1];
  if (n == 3 && off_x == 0) {                                                     // the big screen: all three at once
    uint32_t *__restrict before = side, *__restrict after = side + w;
    mix_bytes((const uint8_t *)row, (const uint8_t *)(row - 1), 85, w * 4, (uint8_t *)before);
    mix_bytes((const uint8_t *)row, (const uint8_t *)(row + 1), 85, w * 4, (uint8_t *)after);
    for (int x = 0; x < w; x++) {
      out[3 * x] = before[x];
      out[3 * x + 1] = row[x];
      out[3 * x + 2] = after[x];
    }
    return;
  }
  for (int i = 0; i < n; i++) {
    float shift = (i + .5f + off_x) / n - .5f;
    int t = (int)(std::fabs(shift) * 256 + .5f);
    const uint32_t *from = row;
    if (t) {
      mix_bytes((const uint8_t *)row, (const uint8_t *)(shift > 0 ? row + 1 : row - 1), t, w * 4, (uint8_t *)side);
      from = side;
    }
    for (int x = 0; x < w; x++) out[x * n + i] = from[x];
  }
}

struct Faces {
  std::vector<uint32_t> data;
  size_t at[STRIPES];
};

void screen_row(const Frame &f, const Faces &faces, const Face *turned, int y, uint32_t *work) {
  int n = f.step;
  uint32_t *out = (uint32_t *)(f.screen + y * f.stride), *face = work + 3 * f.w + 8;
  uint8_t *alpha = (uint8_t *)(face + f.width);
  grow_pixels(f.picture, f.w, f.h, n, y, out, work);

  for (int i = 0; i < STRIPES; i++) {                                             // the far ones first
    int s = f.order[i], w = f.sprite_w[s], h = f.sprite_h[s], x0 = begins(f.middle[s][0], w), r = y - begins(f.middle[s][1], h);
    if (r < 0 || r >= h) continue;
    float inv = 1 / f.unit, inv_table = 1 / f.outline_step, px = (x0 + .5f - f.middle[s][0]) * inv, py = (y + .5f - f.middle[s][1]) * inv;
    // it bulges nowhere inward, so between the first and the last point that it fills it fills them all
    int a = 0, b = w - 1;
    bool any = false;
    auto covered = [&](int c) { return alpha[c] = cover(f, s, turned[s], px + c * inv, py, inv_table); };
    constexpr int SKIP = 4;                                                       // to where it begins, and from the other side where it ends
    while (a + SKIP < w && !covered(a + SKIP)) a += SKIP;
    std::memset(alpha, 0, a);
    for (; a < w && covered(a) != 255; a++) any |= alpha[a] > 0;
    if (a == w && !any) continue;
    while (b - SKIP > a && !covered(b - SKIP)) b -= SKIP;
    std::memset(alpha + b, 0, w - b);
    while (b > a && covered(b) != 255) b--;
    grow_pixels(faces.data.data() + faces.at[s], w / n, h / n, n, r, face, work, off(f.middle[s][0], w), off(f.middle[s][1], h));
    int left = std::max(0, -x0), right = std::min(w, f.width - x0);
    auto blend = [&](int from, int to) {
      for (int c = std::max(from, left); c < std::min(to, right); c++) {
        uint32_t v = alpha[c], under = out[x0 + c], over = face[c], mixed = 0xff000000u;
        if (!v) continue;
        for (int j = 0; j < 24; j += 8) mixed |= ((((over >> j) & 255) * v + ((under >> j) & 255) * (255 - v) + 127) / 255) << j;
        out[x0 + c] = mixed;
      }
    };
    blend(0, a);
    int from = std::max(a, left), to = std::min(b + 1, right);
    if (to > from) std::memcpy(out + x0 + from, face + from, (to - from) * 4);
    blend(std::max(a, b + 1), w);
  }
}

// ***** the steps *****

class Crew {
 public:
  explicit Crew(const Frame &frame) : f(frame) {
    turns.resize(f.count[0] + f.count[1]);
    size_t size = 0;
    for (int s = 0; s < STRIPES; s++) {
      faces.at[s] = size;
      size += (size_t)(f.sprite_w[s] / f.step) * (f.sprite_h[s] / f.step);
      turned.emplace_back(f, s);
      for (int r = 0; r < f.sprite_h[s] / f.step; r++) face_rows.push_back({s, r});
    }
    faces.data.resize(size);
  }

  void work();

 private:
  const Frame &f;
  static constexpr int STEPS = 16;
  std::atomic<int> next[STEPS] = {}, done[STEPS] = {};
  std::atomic<bool> over[STEPS] = {};
  std::mutex lock;
  std::condition_variable turn;
  Faces faces;
  std::vector<Face> turned;
  std::vector<std::vector<int>> turns;
  std::vector<std::pair<int, int>> face_rows;

  // takes pieces of a step, size at a time, until it is over
  template <typename F>
  void share(int now, int count, int size, F &&piece) {
    for (int i; (i = next[now].fetch_add(size)) < count;) {
      int end = std::min(i + size, count);
      for (int k = i; k < end; k++) piece(k);
      if (done[now].fetch_add(end - i) + end - i < count) continue;
      {                                                                           // that was the last
        std::lock_guard<std::mutex> hold(lock);
        over[now].store(true);
      }
      turn.notify_all();
    }
    // most are over sooner than it takes to fall asleep and wake
    for (int i = 0; i < 3000 && !over[now].load(); i++) {
#if defined(__aarch64__)
      __asm__ volatile("yield");
#elif defined(__x86_64__)
      __builtin_ia32_pause();
#endif
    }
    if (over[now].load()) return;
    std::unique_lock<std::mutex> hold(lock);
    turn.wait(hold, [&] { return over[now].load(); });
  }

  static_assert(STEPS >= 11);
};

void Crew::work() {
  std::vector<float> floats(16 * (size_t)f.w + 256), map(2 * (size_t)(f.w / 4) * (f.h / 4) + f.box_w * f.box_h / 16 + 2 * f.w);
  std::vector<uint32_t> pixels(3 * (size_t)(f.w + f.width) + 64);
  int w = f.w, h = f.h, sw = w / 4, sh = h / 4, bw = f.box_w, bh = f.box_h, lines = f.count[0] + f.count[1];
  auto layer = [&](int i) { return std::pair(i >= f.count[0], i >= f.count[0] ? i - f.count[0] : i); };

  share(0, lines, 8, [&](int i) { place_thread(f, layer(i).first, layer(i).second, turns[i]); });
  share(1, lines, 4, [&](int i) { light_thread(f, layer(i).first, layer(i).second); });
  // in bands of columns, so that no two add to the same spot
  int band = std::max(8, w / 32 / 8 * 8), bands = (w + band - 1) / band;
  share(2, 2 * bands, 1, [&](int i) {
    int l = i % 2, from = i / 2 * band, to = std::min(from + band, w);
    add_threads(f, l, from >> l, to >> l, turns.data() + (l ? f.count[0] : 0));
  });
  share(3, h, 8, [&](int r) {
    float *out = f.total + r * w;
    join_row(f.raw[0], f.raw[1], w, w, h, r, f.soften, out, floats.data());
    for (int x = 0; x < w; x++) out[x] /= 1 + out[x] / f.light_max;
  });
  share(4, STRIPES * bh, 8, [&](int i) {
    int s = i / bh, r = i % bh, use = f.box_use[s], left = bw / 2 - use, at = s * bw * bh + left, half = s * (bw / 2) * (bh / 2) + left / 2;
    float *front = f.front + at + r * bw, *cut = f.cut + at + r * bw;
    join_row(f.raw_front[0] + at, f.raw_front[1] + half, 2 * use, bw, bh, r, f.soften, front, floats.data());
    join_row(f.raw_cut[0] + at, f.raw_cut[1] + half, 2 * use, bw, bh, r, f.soften, cut, floats.data());
    // as much as all the light there was held back. That is t / (1 + t / max), so 1 - t / max is what is left
    const float *total = f.total + std::clamp(f.box_at[s][1] + r, 0, h - 1) * w + f.box_at[s][0] + left;
    int from = std::clamp(-f.box_at[s][0] - left, 0, 2 * use), to = std::clamp(w - f.box_at[s][0] - left, from, 2 * use);
    float per = 1 / f.light_max;
    for (int x = from; x < to; x++) {
      float fade = 1 - total[x] * per;
      front[x] *= fade;
      cut[x] *= fade;
    }
  });
  share(5, sh, 8, [&](int r) {
    shrink(f.total, f.small, w, 4, r, r + 1);
    shrink(f.total, f.half, w, 2, 2 * r, 2 * r + 2);
  });
  int dyes = f.dyed ? 5 : 0;
  share(6, 2 + 2 * STRIPES + 3 + dyes, 1, [&](int i) {
    if (i == 0) return blur(f.small, f.near, sw, sh, f.kernels[0], f.reach[0], 1, false, map.data());
    if (i == 1) return blur_wide(f, f.small, f.far, sw, sh, 1, 1, 0, 0, false, map.data());
    if ((i -= 2) < 2 * STRIPES) {
      int at = i / 2 * bw * bh;
      float *small = (i % 2 ? f.small_cut : f.small_front) + at / 16, *soft = (i % 2 ? f.soft_cut : f.soft_front) + at / 16;
      shrink((i % 2 ? f.cut : f.front) + at, small, bw, 4, 0, bh / 4);
      return blur(small, soft, bw / 4, bh / 4, f.kernels[0], f.reach[0], 1, false, map.data());
    }
    if ((i -= 2 * STRIPES) < 3) {
      float *out = f.glow + i * sw * sh;
      blur_wide(f, f.spots + i * sw * sh, out, sw, sh, 2, f.halo_share[0], 3, f.halo_share[1], false, map.data());
      for (int x = 0; x < sw * sh; x++) out[x] = out[x] > 1e-6f ? tone(f.halo * out[x]) : 0;
      return;
    }
    // the paint the ribbon carries. The glow around it is dyed like it
    i -= 3;
    float *dyed = f.raw_dyed[0] + i * sw * sh, *silk = f.raw_dyed[1] + i * sw * sh, *out = f.scratch + i * sw * sh;
    for (int x = 0; x < sw * sh; x++) dyed[x] += silk[x];
    for (int r = 0; r < sh; r++) soften_row(dyed, sw, sw, sh, r, .25f, out + r * sw, floats.data());
    blur_wide(f, dyed, out, sw, sh, 4, .3f, 1, .3f, true, map.data());
  });
  share(7, sh, 8, [&](int r) {
    for (int x = r * sw; x < (r + 1) * sw; x++) f.small[x] = .5f * (f.near[x] + f.far[x]);
    if (!f.dyed) return;                                                        // else, as a share of all the light there
    const float *all = f.scratch + r * sw;
    for (int c = 0; c < 4; c++) {
      const float *in = all + (c + 1) * sw * sh;
      float *out = f.share + (c * sh + r) * sw;
      for (int x = 0; x < sw; x++) out[x] = in[x] / (all[x] + 1e-4f);
    }
  });
  share(8, h, 8, [&](int r) { color_row(f, r, floats.data()); });
  share(9, face_rows.size(), 2, [&](int i) {
    auto [s, r] = face_rows[i];
    paint_row(f, s, r, faces.data.data() + faces.at[s] + (size_t)r * (f.sprite_w[s] / f.step));
  });
  share(10, f.height, 16, [&](int y) { screen_row(f, faces, turned.data(), y, pixels.data()); });
}

// Threads that help the UI's own. They last as long as the screen saver, and sleep between frames
class Helpers {
 public:
  explicit Helpers(int count) {
    std::lock_guard<std::mutex> hold(lock);                                       // they wait for this until all are placed
#ifdef __linux__
    int core = sysconf(_SC_NPROCESSORS_CONF);
    cpu_set_t mine;
    if (sched_getaffinity(0, sizeof(mine), &mine) == 0 && CPU_COUNT(&mine) == 1) ui_core = sched_getcpu();
#endif
    for (int i = 0; i < count; i++) {
      try {
        threads.emplace_back([this] { help(); });
      } catch (const std::system_error &) {
        break;                                                                    // those there are will do
      }
#ifdef __linux__
      // The UI is realtime and kept on one core, where a new thread starts too, and would not get to run. So each is
      // given a core of its own, from here, and once it runs there it may move to any but the UI's
      cpu_set_t one;
      do {
        if (--core == ui_core) core--;
        if (core < 0) break;
        CPU_ZERO(&one);
        CPU_SET(core, &one);
      } while (pthread_setaffinity_np(threads.back().native_handle(), sizeof(one), &one) != 0);  // that one is off
#endif
    }
  }

  ~Helpers() {
    {
      std::lock_guard<std::mutex> hold(lock);
      quit = true;
    }
    wake.notify_all();
    for (auto &t : threads) t.join();
  }

  void draw(const Frame &frame) {
    Crew crew(frame);
    {
      std::lock_guard<std::mutex> hold(lock);
      job = &crew;
      frames++;
    }
    wake.notify_all();
    crew.work();
    // it is drawn. Whoever hasn't come by now needn't, and the others are on their way out
    std::unique_lock<std::mutex> hold(lock);
    job = nullptr;
    left.wait(hold, [&] { return inside == 0; });
  }

 private:
  [[maybe_unused]] int ui_core = -1;   // if it is kept on one
  std::vector<std::thread> threads;
  std::mutex lock;
  std::condition_variable wake, left;
  Crew *job = nullptr;
  int frames = 0, inside = 0;
  bool quit = false;

  void help() {
    std::unique_lock<std::mutex> hold(lock);
#ifdef __linux__
    cpu_set_t most;
    std::memset(&most, 0xff, sizeof(most));
    if (ui_core >= 0) CPU_CLR(ui_core, &most);
    sched_setaffinity(0, sizeof(most), &most);
#endif
    for (int seen = 0;;) {
      wake.wait(hold, [&] { return quit || (job && frames != seen); });
      if (quit) return;
      seen = frames;
      Crew *crew = job;
      inside++;
      hold.unlock();
      crew->work();
      hold.lock();
      if (--inside == 0) left.notify_one();
    }
  }
};

}  // namespace

extern "C" {

__attribute__((visibility("default"))) int logo_ribbon_frame_size() { return sizeof(Frame); }

__attribute__((visibility("default"))) void *logo_ribbon_open(int threads) { return new Helpers(std::clamp(threads, 1, MAX_THREADS) - 1); }

__attribute__((visibility("default"))) void logo_ribbon_draw(void *helpers, const Frame *frame) { ((Helpers *)helpers)->draw(*frame); }

__attribute__((visibility("default"))) void logo_ribbon_close(void *helpers) { delete (Helpers *)helpers; }

}
