<script setup lang="ts">
  import { computed, ref } from 'vue';
  import client from '@/client.ts';
  import type { Direction, UiAdmin, UiDirection } from '@/api.ts';
  import { type ErrorData, getError, setError } from '@/util/fetch-errors.ts';

  const directions: { key: Direction, title: string, icon: string }[] = [
    { key: 'up', title: 'Up', icon: 'mdi-arrow-up' },
    { key: 'left', title: 'Left', icon: 'mdi-arrow-left' },
    { key: 'right', title: 'Right', icon: 'mdi-arrow-right' },
    { key: 'down', title: 'Down', icon: 'mdi-arrow-down' },
  ]

  interface Draft {
    id: string | null
    title: string
    labels: Record<Direction, UiDirection | null>
    postpone: Direction | null
    pixelated: boolean
    default_scale: number
    study_count: number
  }

  const uis = ref<UiAdmin[]>([])
  const loading = ref(true)
  const saving = ref(false)
  const saved = ref(false)
  const error = ref<ErrorData>(getError())
  const draft = ref<Draft>(newDraft())

  function newDraft (): Draft {
    return {
      id: null,
      title: '',
      labels: {
        left: { text: 'No', icon: 'mdi-close', color: 'red' },
        right: { text: 'Yes', icon: 'mdi-check', color: 'green' },
        up: null,
        down: null,
      },
      postpone: null,
      pixelated: true,
      default_scale: 100,
      study_count: 0,
    }
  }

  function toDraft (ui: UiAdmin): Draft {
    const l = ui.labels
    const pick = (d: UiDirection | null | undefined) => d ? { text: d.text ?? '', icon: d.icon ?? '', color: d.color ?? '' } : null
    return {
      id: ui.id,
      title: ui.title,
      labels: { left: pick(l.left), right: pick(l.right), up: pick(l.up), down: pick(l.down) },
      postpone: (ui.postpone || null) as Direction | null,
      pixelated: ui.pixelated ?? true,
      default_scale: ui.default_scale ?? 100,
      study_count: ui.study_count ?? 0,
    }
  }

  function load () {
    client.GET('/v1/uis/')
      .then(result => {
        if (!result.response.ok) {
          setError(error.value, result.error, result.response)
          return
        }
        uis.value = result.data as UiAdmin[]
      })
      .catch(err => console.log(err))
      .finally(() => { loading.value = false })
  }

  onMounted(load)

  function toggle (d: Direction, on: boolean | null) {
    if (on) {
      draft.value.labels[d] = { text: d, icon: '', color: '' }
    } else {
      draft.value.labels[d] = null
      if (draft.value.postpone === d) draft.value.postpone = null
    }
  }

  const enabled = computed(() => directions.filter(d => draft.value.labels[d.key]))

  const valid = computed(() => draft.value.title.trim().length > 0 && enabled.value.length > 0
    && enabled.value.every(d => (draft.value.labels[d.key]?.text ?? '').trim().length > 0))

  function save () {
    const d = draft.value
    const clean = (x: UiDirection | null) => x ? { text: x.text, icon: x.icon || null, color: x.color || null } : null
    const body = {
      title: d.title,
      labels: { left: clean(d.labels.left), right: clean(d.labels.right), up: clean(d.labels.up), down: clean(d.labels.down) },
      postpone: d.postpone,
      pixelated: d.pixelated,
      default_scale: d.default_scale,
    }

    saving.value = true
    // the generated request types list read-only fields (id, study_count) as required
    const request = d.id
      ? client.PATCH('/v1/uis/{id}/', { params: { path: { id: d.id } }, body: body as never })
      : client.POST('/v1/uis/', { body: body as never })

    request
      .then(result => {
        if (!result.response.ok) {
          const detail = result.error as unknown as Record<string, unknown> | undefined
          const first = detail ? Object.values(detail).flat()[0] : undefined
          setError(error.value, { detail: typeof first === 'string' ? first : JSON.stringify(first ?? 'Could not save') }, result.response)
          return
        }
        draft.value = toDraft(result.data as UiAdmin)
        saved.value = true
        load()
      })
      .catch(err => console.log(err))
      .finally(() => { saving.value = false })
  }

  // a tiny checkerboard that makes 'pixelated' visible in the preview
  const sample = (() => {
    try {
      const canvas = document.createElement('canvas')
      canvas.width = canvas.height = 6
      const ctx = canvas.getContext('2d')!
      const colors = ['#7b3f8c', '#d9a6c8', '#f3e1ec', '#a24b8f']
      for (let y = 0; y < 6; y++) for (let x = 0; x < 6; x++) {
        ctx.fillStyle = colors[(x * 3 + y * 5 + (x ^ y)) % colors.length]!
        ctx.fillRect(x, y, 1, 1)
      }
      return canvas.toDataURL()
    } catch { return '' }
  })()

  const previewScale = computed(() => Math.min(draft.value.default_scale, 300) / 100)
</script>

<template>
  <v-container max-width="1200">
    <h2 class="text-h5 mb-4">UI designer</h2>

    <v-row>
      <v-col cols="12" md="3">
        <v-btn
          block
          class="mb-2"
          color="primary"
          prepend-icon="mdi-plus"
          @click="draft = newDraft()"
        >New UI</v-btn>
        <v-progress-linear v-if="loading" indeterminate />
        <v-list density="compact" nav>
          <v-list-item
            v-for="ui in uis"
            :key="ui.id"
            :active="draft.id === ui.id"
            :subtitle="`${ui.study_count} ${ui.study_count === 1 ? 'study' : 'studies'}`"
            :title="ui.title"
            @click="draft = toDraft(ui)"
          />
        </v-list>
      </v-col>

      <v-col cols="12" md="5">
        <v-card variant="outlined">
          <v-card-text>
            <v-text-field v-model="draft.title" label="Title" />

            <v-alert
              v-if="draft.id && draft.study_count > 0"
              class="mb-4"
              density="compact"
              type="warning"
              variant="tonal"
            >
              {{ draft.study_count }} study(ies) use this UI. Changes apply to them immediately.
            </v-alert>

            <v-card
              v-for="d in directions"
              :key="d.key"
              class="mb-3"
              variant="tonal"
            >
              <v-card-text>
                <div class="d-flex align-center">
                  <v-icon class="mr-2">{{ d.icon }}</v-icon>
                  <strong>{{ d.title }}</strong>
                  <v-spacer />
                  <v-switch
                    density="compact"
                    hide-details
                    :model-value="!!draft.labels[d.key]"
                    @update:model-value="toggle(d.key, $event)"
                  />
                </div>
                <template v-if="draft.labels[d.key]">
                  <v-text-field
                    v-model="draft.labels[d.key]!.text"
                    density="compact"
                    label="Text"
                  />
                  <div class="d-flex ga-2">
                    <v-text-field
                      v-model="draft.labels[d.key]!.icon"
                      density="compact"
                      hide-details
                      label="Icon (mdi-…)"
                      :prepend-inner-icon="draft.labels[d.key]!.icon || 'mdi-help'"
                    />
                    <v-text-field
                      v-model="draft.labels[d.key]!.color"
                      density="compact"
                      hide-details
                      label="Color"
                    >
                      <template #prepend-inner>
                        <v-icon :color="draft.labels[d.key]!.color || undefined">mdi-circle</v-icon>
                      </template>
                    </v-text-field>
                  </div>
                </template>
              </v-card-text>
            </v-card>

            <v-select
              v-model="draft.postpone"
              clearable
              hint="Swiping there marks the image for another round."
              :items="enabled.map(d => ({ title: d.title, value: d.key }))"
              label="Postpone direction"
              persistent-hint
            />
            <v-switch v-model="draft.pixelated" color="primary" hide-details label="Pixelated rendering" />
            <v-slider
              v-model="draft.default_scale"
              class="mt-2"
              label="Default scale"
              max="500"
              min="25"
              step="5"
              thumb-label
            >
              <template #append>{{ draft.default_scale }}%</template>
            </v-slider>
          </v-card-text>
          <v-card-actions>
            <v-spacer />
            <v-btn
              color="primary"
              :disabled="!valid"
              :loading="saving"
              variant="flat"
              @click="save"
            >{{ draft.id ? 'Save changes' : 'Create UI' }}</v-btn>
          </v-card-actions>
        </v-card>
      </v-col>

      <v-col cols="12" md="4">
        <div class="text-subtitle-2 mb-2">Preview</div>
        <div class="preview">
          <div v-for="d in directions" :key="d.key" class="hint" :class="`hint-${d.key}`">
            <template v-if="draft.labels[d.key]">
              <v-icon :color="draft.labels[d.key]!.color || undefined" size="28">
                {{ draft.labels[d.key]!.icon || d.icon }}
              </v-icon>
              <div class="text-caption">
                {{ draft.labels[d.key]!.text }}
                <v-icon v-if="draft.postpone === d.key" size="x-small">mdi-clock-outline</v-icon>
              </div>
            </template>
          </div>
          <div class="frame">
            <img
              alt="sample"
              :src="sample"
              :style="{
                width: '100%', height: '100%',
                transform: `scale(${previewScale})`,
                imageRendering: draft.pixelated ? 'pixelated' : 'auto',
              }"
            >
          </div>
        </div>
      </v-col>
    </v-row>

    <v-snackbar v-model="saved" color="success" timeout="2500">Saved</v-snackbar>
  </v-container>

  <FetchError :code="error.code" :show="error.show" :text="error.text" @close="error.show = false" />
</template>

<style scoped>
.preview {
  position: relative;
  aspect-ratio: 1;
  max-width: 320px;
  display: grid;
  grid-template-columns: 56px 1fr 56px;
  grid-template-rows: 56px 1fr 56px;
}
.frame {
  grid-area: 2 / 2;
  overflow: hidden;
  border: 1px solid rgba(var(--v-border-color), var(--v-border-opacity));
}
.hint {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
}
.hint-up { grid-area: 1 / 2; }
.hint-left { grid-area: 2 / 1; }
.hint-right { grid-area: 2 / 3; }
.hint-down { grid-area: 3 / 2; }
</style>
