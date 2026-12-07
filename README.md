# Playbook — Templates de Azure Pipelines

Templates centralizadas de CI/CD para apps .NET, APIs Node/Express y fronts React desplegados en IIS, más los flujos de base de datos (SQL). La idea es que vivan en un repo central de Azure DevOps (`DevOps/pipeline-templates`) y que cada app solo tenga un `azure-pipelines.yml` corto que las consume con `extends`.

## Estructura

```
dotnet/ | express-api/ | react-front/
├── main.yml              CI + CD
├── buildvalidation.yml   Validación de PR (branch policy)
├── rollback.yml          Restaurar el último backup
├── examples/             azure-pipelines.yml, -pr.yml y -rollback.yml para el repo de la app
├── Templates/            Stages y steps (CI, CD, build validation, backup, integridad, extensiones)
└── Pipeline/             Pipelines originales, que aún llaman a las templates directamente
sql/
├── main.yml              CI → paquete → CD
├── pr.yml                Validación de PR
├── examples/             azure-pipelines.yml y -pr.yml para el repo de la base
└── Pipelines/            Templates y pipelines originales
```

| Entrada | Archivo en la app | Cómo corre |
|---|---|---|
| `main.yml` | `azure-pipelines.yml` | Commit a `main`, o a mano eligiendo el ambiente |
| `buildvalidation.yml` / `sql/pr.yml` | `azure-pipelines-pr.yml` | Build validation en la branch policy de `main` |
| `rollback.yml` | `azure-pipelines-rollback.yml` | A mano, eligiendo el ambiente |

## Cómo se usa

1. Copiar los archivos de `<stack>/examples/` en la raíz del repo de la app.
2. Ajustar `appName`, `artifactName` y los parámetros propios del stack. Deben ser los mismos en los tres archivos.
3. Crear un pipeline en Azure DevOps por cada archivo.

```yaml
resources:
  repositories:
    - repository: templates
      type: git
      name: DevOps/pipeline-templates
      ref: refs/tags/v1.0.0

extends:
  template: express-api/main.yml@templates
  parameters:
    environment: prod
    appName: 'miapp-api'
    artifactName: 'MiAppApi'
```

## Parámetros principales

| Parámetro | Default | Uso |
|---|---|---|
| `environment` | (obligatorio) | `dev`, `staging` o `prod`. |
| `appName` | (obligatorio) | Nombre corto para las convenciones de nombres. |
| `artifactName` | (obligatorio) | Nombre del artefacto. |
| `variableGroupCD` | `vg-<appName>-cd-<environment>` | Variables del CD (iisSite, iisApp, SiteUrl, DeployServer…). |
| `variableGroupSecrets` | `vg-<appName>-secrets-<environment>` | Credenciales de Web Deploy (`username`, `password`). |
| `adoEnvironment` | `<ENVIRONMENT>_<artifactName>` | Environment de ADO (ej. `PROD_MiAppApi`). |
| `pool` | según `poolByEnvironment` | `dev` → Pool-Dummy-DEV, `staging` → Pool-Dummy-QA, `prod` → Pool-Dummy-PRD. |
| `backupPath` | `C:\deploy-backups\<artifactName>\<ENVIRONMENT>` | Backups pre-deploy en el servidor. |
| `enableSnykSCA` | `false` | Activa Snyk (requiere la service connection `sc-snyk`). |
| `deployServer`, `healthCheckEndpoint`, `healthCheckRetries`, `enableAutoRollback` | ver `main.yml` | Ajustes del CD. |
| `transformAppSettings` (.NET) | `true` | `false` si appsettings.json no tiene variables que sustituir; si no, FileTransform falla con "Changes are already present in the package". |

Cada stack agrega los suyos: `projectPath`, `dotnetVersion` y `nugetConfigPath` en .NET; `nodeVersion`, `packageManager`, `buildScript` y `outputFolder` (front) en JS, y en el front `workingDirectory` si el `package.json` está en una subcarpeta del repo. La API también necesita `DB_USER`, `DB_PASSWORD`, `DB_SERVER` y `DB_DATABASE` en el variable group del CD.

## Gates fijos

`main.yml` no expone estos controles, así que una app no los puede apagar:

- Escaneo de dependencias (NuGet Audit, npm audit o yarn audit): high y critical fallan; moderate y low solo advierten.
- Snyk, si se activa: falla desde high.
- Integridad: el CI publica `build-metadata.json` con el SHA256 del artefacto y el CD falla si el artefacto descargado no coincide.

## Base de datos (SQL)

`sql/main.yml` sigue las mismas convenciones: variable group `vg-<appName>-cd-sql-<environment>` y environment `<ENVIRONMENT>_BD`. `allowDataLoss` y `dataLossJustification` se declaran como runtime parameters en el `azure-pipelines.yml` de la base (ver ejemplo) y se pasan a la template.

Gates fijos: validación de scripts de pre y post, integridad del paquete, verificación de que el script siga vigente y `ExcludeObjectTypes` (logins, usuarios, permisos y roles). En prod, además, el respaldo COPY_ONLY es obligatorio y con `allowDataLoss` se usa el environment `PROD_BD_DataLoss`, con sus propios aprobadores.

SQL tiene `preBuildSteps`, `postBuildSteps` y `postDeploySteps`, pero no `preDeploySteps`: correrían con acceso a la base antes del respaldo y del script validado.

## Puntos de extensión

| Parámetro | Cuándo corre |
|---|---|
| `preBuildSteps` | Después del restore, antes del build. |
| `postBuildSteps` | Después del build y los scans, antes de empaquetar y calcular el hash. |
| `preDeploySteps` | Después de validar la integridad, antes del backup y el deploy. |
| `postDeploySteps` | Después del health check. |

`Templates/steps-extension.yml` rechaza en compilación los steps `checkout`, `download`, `publish`, `template`, `getPackage` y las tareas de publicar o descargar artefactos, porque podrían cambiar el código o el artefacto por fuera de los controles.

## Required template en prod

En cada environment de prod de Azure DevOps: **Approvals and checks → Required template**, con el repositorio `DevOps/pipeline-templates`, el ref `refs/tags/v1.0.0` (o el tag vigente) y estas rutas. El check acepta varias; basta con que el pipeline extienda de una.

| Environment | Rutas |
|---|---|
| Apps (`PROD_<artifactName>`) | `<stack>/main.yml` y `<stack>/rollback.yml` |
| Base (`PROD_BD`) | `sql/main.yml` |
| Pérdida de datos (`PROD_BD_DataLoss`) | `sql/main.yml` (si no, queda como puerta trasera) |

Así, un pipeline que no extienda de esas templates no puede desplegar a prod.

## Build validation

La validación de PR no usa environments, así que el Required template no aplica. Además, corre con el yml de la rama del PR. Para que nadie quite el `extends` en su propio PR, agregar en la branch policy de `main` revisores obligatorios con filtro de ruta `/azure-pipelines*.yml`.

## Versionado con tags

- Las apps siempre apuntan a un tag (`ref: refs/tags/vX.Y.Z`), nunca a `main`. Un cambio en las templates no afecta a nadie hasta que la app sube de versión.
- **Patch** (`v1.0.1`): correcciones sin cambios de parámetros.
- **Minor** (`v1.1.0`): parámetros nuevos con default; no rompe a nadie.
- **Major** (`v2.0.0`): cambios que rompen (renombrar o quitar parámetros, cambiar convenciones).
- Para publicar una versión: merge a `main`, `git tag v1.1.0` y `git push origin v1.1.0`. Después, actualizar el tag del check "Required template" si cambió.
