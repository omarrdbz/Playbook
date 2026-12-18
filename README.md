# Playbook — Templates de Azure Pipelines

Templates centralizadas de CI/CD para apps .NET y .NET Framework, APIs Node/Express y fronts React desplegados en IIS, más los flujos de base de datos (SQL). La idea es que vivan en un repo central de Azure DevOps (`DevOps/pipeline-templates`) y que cada app solo tenga un `azure-pipelines.yml` corto que las consume con `extends`.

## Inventario de accesos

[Inventario de Azure DevOps](inventario-ado/README.md) consulta los accesos de una organización en modo de solo lectura y genera nueve CSV y un panel HTML local. La carpeta incluye un [ejemplo con datos ficticios](inventario-ado/dashboard_ejemplo.html) para descargar y abrir en el navegador. Guarda los reportes reales fuera del repositorio.

## Estructura

```
dotnet/ | dotnet-framework/ | express-api/ | react-front/ | genexus/
├── main.yml              CI + CD
├── buildvalidation.yml   Validación de PR (branch policy; no aplica a genexus/)
├── rollback.yml          Restaurar el último backup
├── examples/             azure-pipelines.yml, -pr.yml y -rollback.yml para el repo de la app
├── Templates/            Stages y steps (CI, CD, build validation, backup, integridad, extensiones)
└── Pipeline/             Pipelines originales, que aún llaman a las templates directamente (no aplica a dotnet-framework/ ni genexus/)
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
| `healthCheckEndpoint` | `''` (raíz de `SiteUrl`) | Ruta que se agrega a `SiteUrl` para el health check. |
| `healthCheckRetries` | `6` | Intentos del health check. |
| `deployServer`, `enableAutoRollback` | ver `main.yml` | Ajustes del CD. |
| `deploySkipPaths`, `backupSkipPaths` | `[]` | Rutas que el deploy o el backup saltan (ver abajo). |
| `transformAppSettings` (.NET) | `true` | `false` si appsettings.json no tiene variables que sustituir; si no, FileTransform falla con "Changes are already present in the package". |
| `transformWebConfig` (.NET Framework) | `true` | Lo mismo para Web.config (appSettings, connectionStrings y configSections). |

Cada stack agrega los suyos: `projectPath`, `dotnetVersion` y `nugetConfigPath` en .NET; `targetFramework` (4.7, 4.7.1, 4.7.2, 4.8 o 4.8.1), `solutionPath`, `projectPath` y `nugetConfigPath` en .NET Framework; `nodeVersion`, `packageManager`, `buildScript` y `outputFolder` (front) en JS, y en el front `workingDirectory` si el `package.json` está en una subcarpeta del repo.

## .NET Framework

`dotnet-framework/` sigue las mismas convenciones que `dotnet/`, con estas diferencias:

- El CI corre en `windows-latest` con NuGet, MSBuild (VSBuild) y VSTest. Compila la solución completa y publica el proyecto web con Web Deploy a carpeta, que ya aplica `Web.Release.config`.
- Antes del build valida que el agente tenga el targeting pack de `targetFramework` y que el `.csproj` declare esa versión. Si el runtime del agente es menor, falla solo cuando `runTests` es `true`.
- NuGet Audit se evalúa en la salida del `nuget restore` (funciona con `packages.config` y `PackageReference`). Para feeds de Azure Artifacts aplica el mismo `dotnet/nuget.config.example`.
- El CD es el de .NET, pero sustituye variables en `Web.config` en lugar de `appsettings.json`.

### Liberación con aprobación UAT (`enableUatRestriction: true`)

Para apps donde los usuarios deben validar antes de abrir el sitio a todos. El CD se vuelve tres stages:

1. **Deploy restringido** en el environment `<ENVIRONMENT>_<artifactName>_RESTRICTED`: genera backup y despliega con un `<ipSecurity>` en `Web.config` que solo deja entrar las IPs de `MaintenanceAllowedIPs` y localhost.
2. **Aprobación UAT** en el environment `<ENVIRONMENT>_<artifactName>_UAT`: ahí se configuran como aprobadores los usuarios que validan.
3. **Deploy abierto** en el environment de siempre: mismo artefacto sin la restricción y sin backup nuevo. Si falla y `enableAutoRollback` está activo, restaura el backup del paso 1 (la versión anterior).

Requisitos:

- Variable group `vg-<appName>-uat-<environment>` (o `variableGroupUAT`) con `MaintenanceAllowedIPs`: IPs separadas por coma; los rangos van como `IP/SubnetMask`, por ejemplo `10.0.0.0/255.255.255.0`.
- En el servidor IIS: el feature **IP and Domain Restrictions** instalado y la sección desbloqueada (`appcmd unlock config -section:system.webServer/security/ipSecurity`). Si no, el sitio responde 500.19 en el paso 1.
- El health check acepta cualquier respuesta menor a 500, así que el 403 que devuelve el bloqueo no lo hace fallar.
- `preDeploySteps` y `postDeploySteps` corren en los dos deploys.
- Si se rechaza la aprobación, el sitio queda restringido con la versión nueva: correr el rollback para volver a la anterior.

## Exclusiones del deploy y del backup (`deploySkipPaths`, `backupSkipPaths`)

Todos los CD a IIS (no SQL) aceptan dos listas de rutas, independientes entre sí:

| Parámetro | Aplica a | Para qué |
|---|---|---|
| `deploySkipPaths` | Deploy: no copia ni borra esas rutas | Contenido que no se debe desplegar o que solo existe en el servidor. |
| `backupSkipPaths` | Backup y restauración (auto-rollback y rollback manual): no las respalda ni las toca al restaurar | Archivos que no deben inflar el backup. |

Si algo no debe desplegarse ni respaldarse, va en las dos listas:

```yaml
deploySkipPaths:
  - 'uploads'
  - '*.zip'
backupSkipPaths:
  - 'uploads'
  - '*.pdf'             # se despliega, pero no se respalda
  - '*.zip'
```

- Las rutas son relativas a la raíz del sitio; `/` y `\` son equivalentes; `*` es comodín dentro de un nombre. Cada una genera `-skip:objectName=dirPath` y `-skip:objectName=filePath` con una expresión anclada solo al final, así que también coincide en subcarpetas (`*.pdf` aplica a cualquier `.pdf`).
- No admiten comas (Web Deploy las usa como separador).
- La restauración salta lo mismo que el backup, así que un rollback no borra ni regresa esas rutas: se queda lo que haya en el servidor.
- Una ruta solo en `deploySkipPaths` sí se respalda y se restaura: un rollback la regresa a como estaba en el backup. Para contenido propio del servidor (ej. archivos subidos) conviene ponerla en las dos.
- `azure-pipelines-rollback.yml` debe llevar el mismo `backupSkipPaths` que `azure-pipelines.yml`.

## GeneXus

`genexus/` es para apps GeneXus sin GeneXus Server: los desarrolladores compilan en sus equipos y versionan la salida en el repo. Solo tiene `main.yml` y `rollback.yml` (no hay build validation).

- El CI no compila: hace checkout, copia la salida con `CopyFiles` sin lo que no se despliega, valida que el artefacto no quede vacío, calcula la integridad y la procedencia (`technology: genexus-precompiled`) y publica.
- `sourceFolder` indica la carpeta de la salida si no está en la raíz. `packageContents` define qué entra al artefacto (sintaxis de `Contents` de CopyFiles); por default excluye `.git`, `Pipelines/`, `*.yml`, `tests/` y `docs/`. Si se cambia, se reemplaza la lista completa.
- El punto de extensión del CI es `postBuildSteps` (después de copiar, antes del hash).
- El CD y el rollback son los de .NET Framework sin la liberación UAT: `transformWebConfig` y `deploySkipPaths` funcionan igual.

## Archivo .env (API y front)

El `.env` se arma con las variables del variable group del CD que empiezan con `Env.`. Cada `Env.NOMBRE` se vuelve una línea `NOMBRE=valor`:

| Variable group | `.env` |
|---|---|
| `Env.DB_USER = admin` | `DB_USER=admin` |
| `Env.DB_SERVER = srv01` | `DB_SERVER=srv01` |

- Si hay al menos una variable `Env.*`, el `.env` se crea o se sobrescribe completo. Si no hay ninguna, el `.env` que traiga el repo se deja como está.
- **API:** se escribe en la raíz del artefacto durante el CD, después de validar la integridad.
- **Front:** se escribe en `workingDirectory` durante el CI, antes del build, porque React incorpora las variables al compilar. Todo lo que va al `.env` del front queda visible en el JavaScript publicado: no poner secretos ahí.
- Azure DevOps entrega los nombres en mayúsculas (`Env.User` → `USER`), así que conviene nombrarlas ya en mayúsculas.
- Las variables secretas (candado) no se detectan solas: en la API se listan en `envSecrets`, sin el prefijo (ej. `envSecrets: ['DB_PASSWORD']` para `Env.DB_PASSWORD`).
- Valores con espacios o caracteres especiales se escriben entre comillas simples; no se permiten comillas simples ni saltos de línea dentro del valor.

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

## Procedencia SLSA (nivel 1)

Cada artefacto lleva `provenance.intoto.json`: una atestación [in-toto v1](https://github.com/in-toto/attestation/blob/main/spec/v1/statement.md) con predicado de [procedencia SLSA v1](https://slsa.dev/spec/v1.0/provenance), generada por `Templates/steps-provenance.yml`.

| Campo | Contenido |
|---|---|
| `subject` | Cada archivo del artefacto con su SHA256. |
| `buildDefinition` | Stack (`buildType`), repo, rama, pipeline y dependencias resueltas: commit del código y hash de los lockfiles (`packages.lock.json`, `packages.config`, `package-lock.json`, `yarn.lock`…). |
| `runDetails` | Organización de Azure DevOps y tipo de agente (Microsoft-hosted o self-hosted), versión del agente, link al build y fechas. |

Dónde queda:

- Apps (.NET, .NET Framework, API y front): en el artefacto `<artifactName>-metadata-<BuildNumber>-<rama>`, junto a `build-metadata.json`. No se despliega en IIS.
- SQL: dentro del artefacto del DACPAC y del paquete de despliegue.

La atestación no va firmada, así que cubre el nivel 1 de SLSA. `build-metadata.json` y la verificación de hash del CD no cambian.

## Required template en prod

En cada environment de prod de Azure DevOps: **Approvals and checks → Required template**, con el repositorio `DevOps/pipeline-templates`, el ref `refs/tags/v1.0.0` (o el tag vigente) y estas rutas. El check acepta varias; basta con que el pipeline extienda de una.

| Environment | Rutas |
|---|---|
| Apps (`PROD_<artifactName>`) | `<stack>/main.yml` y `<stack>/rollback.yml` |
| Deploy restringido (`PROD_<artifactName>_RESTRICTED`) | `dotnet-framework/main.yml` |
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
