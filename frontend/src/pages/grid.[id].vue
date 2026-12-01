<route lang="yaml">
meta:
  layout: grid
</route>

<script setup lang="ts">
  import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
  import { useRoute } from 'vue-router'
  import client from '@/client.ts'
  import type { CurrentChoices, Direction, Study } from '@/api.ts'
  import { type ErrorData, getError, setError } from '@/util/fetch-errors.ts'

  // Finder-like grid labeling: pick a class, then click / drag over patches. The same answers as in swipe mode are
  // stored (a class is a swipe direction of the study's UI), so exports and swipe mode stay compatible.

  const route = useRoute<'/grid.[id]'>()
  const error = ref<ErrorData>(getError())
  const fatal = ref(false)

  const GAP = 6
  const PAD = 10
  const OVERSCAN_ROWS = 3
  const FLUSH_DELAY = 500
  const CHUNK = 2000
  const SIZE_KEY = 'swan.grid.patchSize'

  const FALLBACK_COLORS: Record<Direction, string> = { left: '#1e88e5', right: '#e53935', up: '#43a047', down: '#fb8c00' }
  const ORDER: Direction[] = ['left', 'right', 'up', 'down']

  interface ClassDef { key: Direction, text: string, icon: string, color: string }

  const study = shallowRef<Study | null>(null)
  const classes = ref<ClassDef[]>([])
  const choices = ref<Record<number, Direction>>({})

  function readSize (): number {
    try {
      const v = Number(localStorage.getItem(SIZE_KEY))
      return v >= 48 && v <= 400 ? v : 128
    } catch { return 128 }
  }

  const patchSize = ref(readSize())
  watch(patchSize, v => {
    try { localStorage.setItem(SIZE_KEY, String(v)) } catch { /* private mode */ }
  })

  const activeClass = ref<Direction | null>(null) // null = selection mode
  const filter = ref<'all' | 'unclassified' | Direction>('all')
  const selected = shallowRef(new Set<number>())
  const displayed = shallowRef<number[]>([])

  function cssColor (c: ClassDef): string {
    return c.color && CSS.supports('color', c.color) ? c.color : FALLBACK_COLORS[c.key]
  }

  function classOf (key: Direction | undefined): ClassDef | undefined {
    return key ? classes.value.find(c => c.key === key) : undefined
  }

  // ---- loading
  async function load () {
    const { data, error: err, response } = await client.GET('/v1/studies/{id}/', { params: { path: { id: route.params.id } } })
    if (err || !data) {
      setError(error.value, err, response)
      fatal.value = true
      return
    }
    study.value = data
    const labels = data.ui.labels as Record<Direction, { text?: string | null, icon?: string | null, color?: string | null } | null>
    classes.value = ORDER.filter(d => labels[d]).map(d => ({
      key: d,
      text: labels[d]!.text || d,
      icon: labels[d]!.icon || 'mdi-label',
      color: labels[d]!.color || '',
    }))

    const current = await client.GET('/v1/classify/{id}/all/', { params: { path: { id: route.params.id } } })
    if (current.response.ok) {
      const map: Record<number, Direction> = {}
      for (const c of (current.data as CurrentChoices).choices) map[c.index] = c.choice as Direction
      choices.value = map
    } else {
      setError(error.value, current.error, current.response)
    }
    rebuild()
  }

  function rebuild () {
    const n = study.value?.length ?? 0
    const result: number[] = []
    for (let i = 0; i < n; i++) {
      const c = choices.value[i]
      if (filter.value === 'all' || (filter.value === 'unclassified' ? !c : c === filter.value)) result.push(i)
    }
    displayed.value = result
    selected.value = new Set()
  }
  watch(filter, rebuild)

  // ---- virtual grid
  const scroller = ref<HTMLElement | null>(null)
  const viewport = ref({ width: 800, height: 600 })
  const scrollTop = ref(0)

  const cols = computed(() => Math.max(1, Math.floor((viewport.value.width - 2 * PAD + GAP) / (patchSize.value + GAP))))
  const rowHeight = computed(() => patchSize.value + GAP)
  const rowCount = computed(() => Math.ceil(displayed.value.length / cols.value))
  const totalHeight = computed(() => rowCount.value * rowHeight.value + 2 * PAD)

  const firstRow = computed(() => Math.max(0, Math.floor((scrollTop.value - PAD) / rowHeight.value) - OVERSCAN_ROWS))
  const lastRow = computed(() => Math.min(rowCount.value - 1, Math.ceil((scrollTop.value + viewport.value.height) / rowHeight.value) + OVERSCAN_ROWS))

  const visible = computed(() => {
    const result: { pos: number, index: number, top: number, left: number }[] = []
    for (let row = firstRow.value; row <= lastRow.value; row++) {
      for (let col = 0; col < cols.value; col++) {
        const pos = row * cols.value + col
        if (pos >= displayed.value.length) break
        result.push({
          pos,
          index: displayed.value[pos]!,
          top: PAD + row * rowHeight.value,
          left: PAD + col * (patchSize.value + GAP),
        })
      }
    }
    return result
  })

  let observer: ResizeObserver | undefined
  let frame = 0

  onMounted(() => {
    load()
    if (!scroller.value) return
    const measure = () => {
      viewport.value = { width: scroller.value!.clientWidth, height: scroller.value!.clientHeight }
    }
    measure()
    observer = new ResizeObserver(measure)
    observer.observe(scroller.value)
    window.addEventListener('keydown', onKey)
    window.addEventListener('beforeunload', onBeforeUnload)
  })

  onBeforeUnmount(() => {
    observer?.disconnect()
    cancelAnimationFrame(frame)
    clearTimeout(flushTimer)
    window.removeEventListener('keydown', onKey)
    window.removeEventListener('beforeunload', onBeforeUnload)
    // do not lose what was clicked in the last half second
    if (Object.keys(pending).length > 0) void flush()
  })

  function onScroll () {
    cancelAnimationFrame(frame)
    frame = requestAnimationFrame(() => { scrollTop.value = scroller.value?.scrollTop ?? 0 })
  }

  // keep the position when the patch size changes
  watch(patchSize, async (_, oldSize) => {
    const el = scroller.value
    if (!el) return
    const oldRow = (el.scrollTop - PAD) / (oldSize + GAP)
    const oldCols = Math.max(1, Math.floor((viewport.value.width - 2 * PAD + GAP) / (oldSize + GAP)))
    const firstPos = Math.max(0, oldRow) * oldCols
    await nextTick()
    el.scrollTop = PAD + (firstPos / cols.value) * rowHeight.value
    scrollTop.value = el.scrollTop
  })

  // ---- saving
  const pending: Record<number, Direction> = {}
  let flushTimer: ReturnType<typeof setTimeout> | undefined
  const saving = ref(false)
  const unsaved = ref(0)
  const saveFailed = ref(false)

  function queue (items: Record<number, Direction>) {
    Object.assign(pending, items)
    unsaved.value = Object.keys(pending).length
    clearTimeout(flushTimer)
    flushTimer = setTimeout(flush, FLUSH_DELAY)
  }

  async function flush () {
    if (saving.value) {
      // a request is running, try again afterwards
      flushTimer = setTimeout(flush, FLUSH_DELAY)
      return
    }
    const entries = Object.entries(pending).map(([index, choice]) => ({ index: Number(index), choice }))
    if (entries.length === 0) return

    saving.value = true
    saveFailed.value = false
    try {
      for (let i = 0; i < entries.length; i += CHUNK) {
        const chunk = entries.slice(i, i + CHUNK)
        const { error: err, response } = await client.POST('/v1/classify/bulk/', {
          body: { study: route.params.id, items: chunk },
        })
        if (!response.ok) {
          setError(error.value, err, response)
          saveFailed.value = true
          return
        }
        for (const item of chunk) {
          // keep the entry if it was changed again while the request was running
          if (pending[item.index] === item.choice) delete pending[item.index]
        }
      }
    } catch (err) {
      console.log(err)
      saveFailed.value = true
    } finally {
      saving.value = false
      unsaved.value = Object.keys(pending).length
      if (unsaved.value > 0 && !saveFailed.value) flushTimer = setTimeout(flush, FLUSH_DELAY)
    }
  }

  function onBeforeUnload (e: BeforeUnloadEvent) {
    if (unsaved.value > 0) e.preventDefault()
  }

  // ---- interaction
  function assign (positions: number[], cls: Direction) {
    const items: Record<number, Direction> = {}
    const next = { ...choices.value }
    for (const pos of positions) {
      const index = displayed.value[pos]
      if (index === undefined || next[index] === cls) continue
      next[index] = cls
      items[index] = cls
    }
    if (Object.keys(items).length === 0) return
    choices.value = next
    queue(items)
  }

  function setSelected (positions: number[], on: boolean) {
    const next = new Set(selected.value)
    for (const pos of positions) {
      if (on) next.add(pos)
      else next.delete(pos)
    }
    selected.value = next
  }

  function applyToSelection () {
    if (!activeClass.value || selected.value.size === 0) return
    assign([...selected.value], activeClass.value)
    selected.value = new Set()
  }

  function posAt (clientX: number, clientY: number): number | null {
    const el = scroller.value
    if (!el) return null
    const rect = el.getBoundingClientRect()
    const x = clientX - rect.left - PAD
    const y = clientY - rect.top + el.scrollTop - PAD
    if (x < 0 || y < 0) return null
    const col = Math.floor(x / (patchSize.value + GAP))
    const row = Math.floor(y / rowHeight.value)
    const pos = row * cols.value + col
    return col < cols.value && pos < displayed.value.length ? pos : null
  }

  let dragging = false
  let dragOn = true // selection mode: whether the drag selects or deselects
  let anchor: number | null = null
  let lastPoint: { x: number, y: number } | null = null
  let touchHandled = false

  function act (positions: number[]) {
    if (activeClass.value) assign(positions, activeClass.value)
    else setSelected(positions, dragOn)
  }

  function onPointerDown (e: PointerEvent) {
    // taps on touch screens are handled by the click event (dragging scrolls there)
    touchHandled = e.pointerType === 'touch'
    if (touchHandled || e.button !== 0) return
    const pos = posAt(e.clientX, e.clientY)
    if (pos === null) return
    e.preventDefault()
    scroller.value?.setPointerCapture(e.pointerId)

    dragOn = activeClass.value ? true : !selected.value.has(pos)
    if (e.shiftKey && anchor !== null) {
      const [a, b] = anchor < pos ? [anchor, pos] : [pos, anchor]
      act(Array.from({ length: b - a + 1 }, (_, i) => a + i))
    } else {
      act([pos])
      anchor = pos
    }
    dragging = true
    lastPoint = { x: e.clientX, y: e.clientY }
  }

  function onPointerMove (e: PointerEvent) {
    if (!dragging || !lastPoint) return
    // walk along the pointer path so quick moves do not skip patches
    const dx = e.clientX - lastPoint.x
    const dy = e.clientY - lastPoint.y
    const steps = Math.max(1, Math.ceil(Math.hypot(dx, dy) / Math.max(8, patchSize.value / 2)))
    const hit: number[] = []
    for (let s = 1; s <= steps; s++) {
      const pos = posAt(lastPoint.x + dx * s / steps, lastPoint.y + dy * s / steps)
      if (pos !== null) hit.push(pos)
    }
    lastPoint = { x: e.clientX, y: e.clientY }
    if (hit.length > 0) {
      act(hit)
      anchor = hit[hit.length - 1]!
    }
  }

  function onPointerUp (e: PointerEvent) {
    dragging = false
    lastPoint = null
    if (scroller.value?.hasPointerCapture(e.pointerId)) scroller.value.releasePointerCapture(e.pointerId)
  }

  function onClick (e: MouseEvent) {
    if (!touchHandled) return
    touchHandled = false
    const pos = posAt(e.clientX, e.clientY)
    if (pos === null) return
    dragOn = activeClass.value ? true : !selected.value.has(pos)
    act([pos])
    anchor = pos
  }

  function chooseClass (key: Direction | null) {
    activeClass.value = key
  }

  function onKey (e: KeyboardEvent) {
    const target = e.target as HTMLElement | null
    if (target && ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName)) return

    if (e.key >= '1' && e.key <= '9') {
      const c = classes.value[Number(e.key) - 1]
      if (c) chooseClass(c.key)
    } else if (e.key === '0') {
      chooseClass(null)
    } else if (e.key === 'Escape') {
      if (selected.value.size > 0) selected.value = new Set()
      else chooseClass(null)
    } else if (e.key === 'Enter') {
      applyToSelection()
    } else if ((e.key === 'a' || e.key === 'A') && (e.metaKey || e.ctrlKey) && !activeClass.value) {
      e.preventDefault()
      selected.value = new Set(displayed.value.map((_, i) => i))
    }
  }

  function jumpToUnclassified () {
    const el = scroller.value
    if (!el) return
    const from = Math.floor(Math.max(0, el.scrollTop - PAD) / rowHeight.value) * cols.value
    const order = [...displayed.value.keys()]
    const pos = order.slice(from + 1).concat(order.slice(0, from + 1)).find(p => !choices.value[displayed.value[p]!])
    if (pos === undefined) return
    el.scrollTo({ top: PAD + Math.floor(pos / cols.value) * rowHeight.value - GAP })
  }

  // ---- numbers for the toolbar
  const total = computed(() => study.value?.length ?? 0)
  const classified = computed(() => Object.keys(choices.value).length)
  const counts = computed(() => {
    const result: Partial<Record<Direction, number>> = {}
    for (const c of Object.values(choices.value)) result[c] = (result[c] ?? 0) + 1
    return result
  })

  const filterItems = computed(() => [
    { title: 'All', value: 'all' },
    { title: 'Unclassified', value: 'unclassified' },
    ...classes.value.map(c => ({ title: c.text, value: c.key })),
  ])

  function src (index: number): string {
    return `/v1/studies/${route.params.id}/${index}/`
  }
</script>

<template>
  <div class="grid-root">
    <div class="toolbar">
      <v-btn
        density="comfortable"
        icon="mdi-arrow-left"
        title="Back"
        to="/overview"
        variant="text"
      />
      <div class="title text-subtitle-1 text-truncate">{{ study?.title ?? 'Grid' }}</div>

      <div class="palette">
        <v-btn
          density="comfortable"
          prepend-icon="mdi-cursor-default-click"
          size="small"
          :variant="activeClass === null ? 'flat' : 'outlined'"
          @click="chooseClass(null)"
        >Select <kbd>0</kbd></v-btn>
        <v-btn
          v-for="(c, i) in classes"
          :key="c.key"
          :color="cssColor(c)"
          density="comfortable"
          :prepend-icon="c.icon"
          size="small"
          :variant="activeClass === c.key ? 'flat' : 'outlined'"
          @click="chooseClass(c.key)"
        >{{ c.text }} <kbd>{{ i + 1 }}</kbd>
          <v-chip class="ml-2" size="x-small" variant="flat">{{ counts[c.key] ?? 0 }}</v-chip>
        </v-btn>
        <v-btn
          v-if="selected.size > 0"
          color="primary"
          :disabled="!activeClass"
          prepend-icon="mdi-check-all"
          size="small"
          variant="flat"
          @click="applyToSelection"
        >
          Apply to {{ selected.size }} <kbd>↵</kbd>
        </v-btn>
        <v-btn
          v-if="selected.size > 0"
          icon="mdi-close"
          size="x-small"
          title="Clear selection (Esc)"
          variant="text"
          @click="selected = new Set()"
        />
      </div>

      <v-spacer />

      <v-select
        v-model="filter"
        density="compact"
        hide-details
        :items="filterItems"
        label="Show"
        style="max-width: 160px"
        variant="outlined"
      />
      <div class="size">
        <v-icon size="small">mdi-image-size-select-small</v-icon>
        <v-slider
          v-model="patchSize"
          density="compact"
          hide-details
          max="400"
          min="48"
          step="4"
          style="width: 140px"
          :title="`Patch size: ${patchSize}px`"
        />
        <v-icon size="small">mdi-image-size-select-large</v-icon>
      </div>
      <v-btn
        icon="mdi-arrow-down-circle-outline"
        size="small"
        title="Jump to next unclassified"
        variant="text"
        @click="jumpToUnclassified"
      />

      <div class="status text-caption">
        <span>{{ classified }} / {{ total }}</span>
        <v-progress-circular v-if="saving" indeterminate size="14" width="2" />
        <v-chip
          v-else-if="saveFailed"
          color="error"
          size="x-small"
          variant="flat"
          @click="flush"
        >{{ unsaved }} unsaved – retry</v-chip>
        <v-icon v-else-if="unsaved > 0" size="small">mdi-cloud-upload-outline</v-icon>
        <v-icon v-else color="success" size="small">mdi-cloud-check-outline</v-icon>
      </div>
    </div>

    <div
      ref="scroller"
      class="scroller"
      :class="{ 'is-paint': activeClass }"
      @click="onClick"
      @pointerdown="onPointerDown"
      @pointermove="onPointerMove"
      @pointerup="onPointerUp"
      @scroll.passive="onScroll"
    >
      <div class="canvas" :style="{ height: totalHeight + 'px' }">
        <div
          v-for="cell in visible"
          :key="cell.index"
          class="cell"
          :class="{ 'is-selected': selected.has(cell.pos) }"
          :style="{
            top: cell.top + 'px',
            left: cell.left + 'px',
            width: patchSize + 'px',
            height: patchSize + 'px',
            borderColor: classOf(choices[cell.index]) ? cssColor(classOf(choices[cell.index])!) : undefined,
          }"
          :title="`#${cell.index}`"
        >
          <img
            alt=""
            class="patch"
            :class="{ pixelated: study?.ui.pixelated }"
            decoding="async"
            draggable="false"
            loading="lazy"
            :src="src(cell.index)"
          >
          <div
            v-if="classOf(choices[cell.index])"
            class="badge"
            :style="{ background: cssColor(classOf(choices[cell.index])!) }"
          >
            <v-icon color="white" :size="patchSize < 80 ? 'x-small' : 'small'">
              {{ classOf(choices[cell.index])!.icon }}
            </v-icon>
          </div>
        </div>

        <div v-if="study && displayed.length === 0" class="empty text-medium-emphasis">
          Nothing to show for this filter.
        </div>
      </div>
    </div>
  </div>

  <FetchError :code="error.code" :show="error.show" :text="error.text" @close="error.show = false" />
  <v-overlay :model-value="fatal" persistent scrim="black" />
</template>

<style scoped>
.grid-root {
  display: flex;
  flex-direction: column;
  height: 100vh;
  background: rgb(var(--v-theme-background));
}
.toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 12px;
  padding: 6px 12px;
  border-bottom: 1px solid rgba(var(--v-border-color), var(--v-border-opacity));
  background: rgb(var(--v-theme-surface));
}
.title { max-width: 240px; font-weight: 500; }
.palette { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.palette kbd {
  margin-left: 6px;
  padding: 0 4px;
  border: 1px solid currentColor;
  border-radius: 3px;
  font-size: 0.7em;
  opacity: 0.7;
}
.size { display: flex; align-items: center; gap: 6px; }
.status { display: flex; align-items: center; gap: 8px; min-width: 110px; justify-content: flex-end; }

.scroller {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  position: relative;
  user-select: none;
  -webkit-user-select: none;
  cursor: default;
}
.scroller.is-paint { cursor: crosshair; }
.canvas { position: relative; width: 100%; }

.cell {
  position: absolute;
  box-sizing: border-box;
  border: 3px solid transparent;
  border-radius: 4px;
  overflow: hidden;
  background: rgba(var(--v-theme-on-surface), 0.08);
}
.cell.is-selected { outline: 3px solid rgb(var(--v-theme-primary)); outline-offset: -3px; }
.cell.is-selected::after {
  content: '';
  position: absolute;
  inset: 0;
  background: rgba(var(--v-theme-primary), 0.25);
  pointer-events: none;
}
.patch { width: 100%; height: 100%; object-fit: contain; display: block; pointer-events: none; }
.patch.pixelated { image-rendering: pixelated; }
.badge {
  position: absolute;
  right: 0;
  bottom: 0;
  padding: 1px 3px;
  border-top-left-radius: 4px;
  line-height: 1;
}
.empty { position: absolute; inset: 40px 0 auto 0; text-align: center; }
</style>
