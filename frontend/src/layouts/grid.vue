<template>
  <v-main class="grid-main">
    <Suspense>
      <router-view />

      <template #fallback>
        Loading
      </template>
    </Suspense>
  </v-main>
</template>

<style scoped>
.grid-main {
  height: 100vh;
  overflow: hidden;
}
</style>
