// Un tipo di job = un'icona (forma) e una famiglia (colore). Riccardo, 14/12/2026:
// «distinguiamo per colore le repliche dai backup e dalle migrazioni, e così anche le
// voci del menu». Le famiglie si distinguono anche per luminanza (Riccardo è daltonico):
// repliche ciano, backup chiaro con segno navy, migrazioni lilla (il giallo è degli avvisi), snapshot grigio.
// Base per l'elenco unico dei job: chi mostra un tipo di job passa da qui.

export type FamigliaJob = 'replica' | 'backup' | 'migrazione' | 'snapshot'

export type TipoJob =
  | 'replica_zfs' | 'replica_pbs' | 'replica_dati'
  | 'backup_pbs' | 'backup_pc' | 'backup_app' | 'backup_host'
  | 'migrazione' | 'snapshot' | 'ripristino_pbs'

export const TIPI_JOB: Record<TipoJob, { icona: string; famiglia: FamigliaJob; sigla: string }> = {
  replica_zfs: { icona: 'copy', famiglia: 'replica', sigla: 'REP' },
  replica_pbs: { icona: 'git-compare-arrows', famiglia: 'replica', sigla: 'RPB' },
  replica_dati: { icona: 'folder-sync', famiglia: 'replica', sigla: 'DAT' },
  backup_pbs: { icona: 'archive', famiglia: 'backup', sigla: 'BKP' },
  backup_pc: { icona: 'laptop', famiglia: 'backup', sigla: 'PC' },
  backup_app: { icona: 'database', famiglia: 'backup', sigla: 'APP' },
  backup_host: { icona: 'server', famiglia: 'backup', sigla: 'HST' },
  migrazione: { icona: 'arrow-right-left', famiglia: 'migrazione', sigla: 'MIG' },
  snapshot: { icona: 'camera', famiglia: 'snapshot', sigla: 'SNP' },
  ripristino_pbs: { icona: 'rotate-ccw', famiglia: 'backup', sigla: 'RIP' },
}
