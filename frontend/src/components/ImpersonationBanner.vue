<script setup lang="ts">
  import { ref, watch } from 'vue'
  import { useAppStore } from '@/stores/app.ts'
  import client from '@/client.ts'

  // Shown on every page while a staff user looks at the app as somebody else.
  const store = useAppStore()
  const username = ref('')
  const impersonator = ref<string | null>(null)
  const stopping = ref(false)

  watch(() => store.loggedIn, loggedIn => {
    if (!loggedIn) {
      impersonator.value = null
      return
    }
    client.GET('/v1/auth/status/')
      .then(res => {
        username.value = res.data?.username ?? ''
        impersonator.value = res.data?.impersonator ?? null
      })
      .catch(error => console.log(error))
  }, { immediate: true })

  function stop () {
    stopping.value = true
    client.POST('/v1/auth/impersonate/stop/')
      .then(res => {
        if (!res.response.ok) {
          // e.g. the staff user lost their access: the session is gone, so start over
          store.logOff()
        }
        // the session (and its CSRF token) changed: start the app fresh
        window.location.hash = res.response.ok ? '#/admin/users' : '#/login'
        window.location.reload()
      })
      .catch(error => console.log(error))
      .finally(() => { stopping.value = false })
  }
</script>

<template>
  <v-system-bar
    v-if="impersonator"
    class="justify-center ga-3"
    color="warning"
    height="36"
  >
    <v-icon>mdi-account-eye</v-icon>
    <span>
      Viewing as <strong>{{ username }}</strong> (you are {{ impersonator }}) – read-only, nothing is saved
    </span>
    <v-btn
      density="comfortable"
      :loading="stopping"
      size="small"
      variant="flat"
      @click="stop"
    >Stop</v-btn>
  </v-system-bar>
</template>
